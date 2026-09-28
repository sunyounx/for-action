import io
import logging
import os
import subprocess
import sys
import threading
import traceback
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request
from src.process_runner import run_logged_process

KST = timezone(timedelta(hours=9))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("pipeline")

app = Flask(__name__)

# 계산 파이프라인의 실제 경과시간 제한. stdout 출력 유무와 무관하게 적용.
PIPELINE_TIMEOUT_SEC = int(os.environ.get("PIPELINE_TIMEOUT_SEC", str(6 * 3600)))
# 01시 계산(defer)은 11시 전송 전에 끝나야 의미가 있으므로, 고정 6h(07시 강제종료) 대신
# 이 시각까지 실행을 허용한다. 07시~11시 사이의 유휴 4시간 때문에 뒤 브랜드가 통째로 잘리던 문제 방지.
DEFER_DEADLINE_KST = (10, 45)
SEND_HOUR_KST = 11

last_run = {"reviews": None, "instagram": None, "status": "idle", "error": None,
            "started_at": None, "last_progress_at": None}
_lock = threading.Lock()
_scheduler_started = False


def _now_kst():
    return datetime.now(KST)


def _defer_timeout_sec():
    """defer 계산의 제한시간 = 지금부터 오늘 10:45 KST까지. 늦게 시작한 경우에도 최소 PIPELINE_TIMEOUT_SEC는 보장."""
    now = _now_kst()
    deadline = now.replace(hour=DEFER_DEADLINE_KST[0], minute=DEFER_DEADLINE_KST[1], second=0, microsecond=0)
    remaining = int((deadline - now).total_seconds())
    return max(PIPELINE_TIMEOUT_SEC, remaining, 3600)


def _daily_job(no_chat=False, defer=False):
    """파이프라인 실행. defer=True면 Teams 전송을 즉시 하지 않고 큐(pending_teams)에 적재만 한다.

    스케줄: 01:00 계산(defer=True) → 11:00 _send_job이 큐를 일괄 전송.
    수동 /run은 defer=False(즉시 전송)이 기본.
    """
    with _lock:
        if last_run["status"] == "running":
            logger.info("이미 실행 중 — 건너뜀")
            return
        last_run["status"] = "running"
        last_run["error"] = None
        last_run["started_at"] = _now_kst().isoformat()
        last_run["last_progress_at"] = None

    mode = "계산(전송 보류)" if defer else "계산+즉시전송"
    logger.info(f"스케줄 실행 시작 [{mode}]: {_now_kst().strftime('%Y-%m-%d %H:%M:%S KST')}")

    def _run():
        try:
            # --yesterday를 넘기면 모든 브랜드가 강제로 '어제' 기준이 되어 브랜드별 date_offset이 무시된다.
            # 플래그를 빼면 브랜드별 date_offset이 적용된다(미지정 시 기본 1 = 어제). 에이지앳랩스는 date_offset:2 → 이틀 전.
            cmd = [sys.executable, "main.py", "--source", "sheets"]
            if no_chat:
                cmd.append("--no-chat")
            env = {**os.environ, "PYTHONUNBUFFERED": "1"}
            if defer:
                # 01시 계산 단계: 모든 Teams 전송을 큐에 적재만 하고, 11시 _send_job이 일괄 발송
                env["TEAMS_DEFER"] = "1"
            def log_line(line):
                logger.info(f"[pipeline] {line}")
                with _lock:
                    last_run["last_progress_at"] = _now_kst().isoformat()

            timeout = _defer_timeout_sec() if defer else PIPELINE_TIMEOUT_SEC
            try:
                returncode = run_logged_process(
                    cmd, env=env, timeout=timeout, on_line=log_line,
                    on_heartbeat=lambda elapsed: logger.info(
                        "[pipeline watchdog] 실행 중: %s초 경과", elapsed),
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError(
                    f"main.py 시간 초과({timeout}s) — 프로세스를 강제 종료했습니다."
                )

            if returncode != 0:
                raise RuntimeError(f"main.py exited with code {returncode}")

            with _lock:
                now = _now_kst().isoformat()
                last_run["reviews"] = now
                last_run["instagram"] = now
                last_run["status"] = "success"
                last_run["error"] = None
            logger.info(f"스케줄 실행 완료: {_now_kst().strftime('%Y-%m-%d %H:%M:%S KST')}")

        except Exception as e:
            logger.error(f"스케줄 오류: {traceback.format_exc()}")
            with _lock:
                last_run["status"] = "error"
                last_run["error"] = str(e)
        finally:
            # 계산이 11시 전송 이후에 끝났으면(지연·재시작 후 재계산) 큐에 남은 카드를 바로 보낸다.
            # 그렇지 않으면 11시 flush가 이미 지나 다음날까지 발송되지 않는다.
            if defer and _now_kst().hour >= SEND_HOUR_KST:
                logger.info("[지연 전송] 계산이 11시 이후 종료 → 큐 즉시 전송")
                _send_job()

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def _send_job():
    """11:00 — 6시 계산 단계에서 큐(pending_teams)에 쌓아둔 Teams payload를 일괄 전송."""
    from src.notifier import flush_pending_teams
    try:
        n = flush_pending_teams()
        logger.info(f"[11시 전송] Teams 큐 일괄 전송 완료: {n}건")
    except Exception as e:
        logger.error(f"[11시 전송] 실패: {e}")


def _pending_counts():
    """(대기 중 전체 건수, 오늘(KST) 적재된 건수). created_at은 서버 로컬 naive 시각으로 저장된다."""
    from src import db
    since_midnight = _now_kst() - _now_kst().replace(hour=0, minute=0, second=0, microsecond=0)
    today_start_local = (datetime.now() - since_midnight).isoformat()
    _cols, rows = db.execute(
        "SELECT COUNT(*) FILTER (WHERE status IN ('pending','sending')), "
        "COUNT(*) FILTER (WHERE created_at >= %s) FROM pending_teams",
        (today_start_local,),
        fetch=True,
    )
    return int(rows[0][0] or 0), int(rows[0][1] or 0)


def _boot_catchup():
    """워커 재시작으로 인메모리 스케줄(01시 계산/11시 전송)을 놓친 경우 복구.

    - 11시 이후 기동 + 큐에 미발송 건 존재 → 즉시 전송(11시 flush 누락분)
    - 01:00~10:00 기동 + 오늘 적재 0건 → 계산 재실행(01시 계산이 재시작으로 죽은 경우)
    """
    if os.environ.get("CATCHUP_ON_BOOT", "1") == "0" or not os.getenv("DATABASE_URL"):
        return
    try:
        pending, today = _pending_counts()
    except Exception as e:
        logger.warning(f"[기동 복구] 큐 조회 실패(건너뜀): {e}")
        return
    hour = _now_kst().hour
    if hour >= SEND_HOUR_KST and pending:
        logger.info(f"[기동 복구] 11시 이후 기동, 미발송 {pending}건 → 즉시 전송")
        _send_job()
    elif 1 <= hour < 10 and today == 0:
        logger.info("[기동 복구] 오늘 계산 결과 없음(01시 계산 유실 추정) → 계산 재실행")
        _daily_job(defer=True)
    else:
        logger.info(f"[기동 복구] 조치 없음 (KST {hour}시, 미발송 {pending}건, 오늘 적재 {today}건)")


def _refresh_token_job():
    from src.token_refresh import ensure_valid_token
    try:
        ensure_valid_token()
    except Exception as e:
        logger.error(f"토큰 갱신 실패: {e}")


def _db_keepalive_job():
    from src import db
    try:
        db.execute("SELECT 1")
        logger.debug("DB keepalive ping OK")
    except Exception as e:
        logger.warning(f"DB keepalive ping 실패 (풀 리셋됨): {e}")


# 일회성 큐 정리용 고정 컷오프(KST). 발송 누락으로 큐에 남은 지난 인스타 인사이트 3건
# (모두 이 시각 이전 생성)을 폐기한다. 계산이 01:00로 옮겨진 뒤 신규 항목은 미래 날짜 01시경
# 생성되어 항상 이 컷오프 '이후'이므로, 매 기동 시 호출돼도 과거의 그 3건 외에는 절대 매칭되지 않는다.
_STALE_PENDING_CUTOFF = "2026-06-10T12:00:00"


def _purge_stale_pending_once():
    """발송되지 못한 채 큐(pending_teams)에 남은 지난 인스타 인사이트를 Teams 전송 없이 폐기.

    운영 DB 대상 일회성 정리. 고정 컷오프(_STALE_PENDING_CUTOFF) 이전 생성 행만 삭제하므로
    이후 정상 적재되는 신규 항목에는 영향을 주지 않는다(자연 멱등).
    """
    from src import db
    if not os.getenv("DATABASE_URL"):
        return
    try:
        _cols, rows = db.execute(
            "DELETE FROM pending_teams WHERE created_at < %s RETURNING id",
            (_STALE_PENDING_CUTOFF,),
            fetch=True,
        )
        n = len(rows) if rows else 0
        if n:
            logger.info(f"미발송 큐 일회성 정리: 지난 항목 {n}건 폐기(전송 안 함)")
    except Exception as e:
        logger.warning(f"미발송 큐 일회성 정리 실패(무시하고 계속): {e}")


def _ensure_scheduler():
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    from src import db
    db.init_tables()

    # 발송 누락으로 큐에 남은 지난 미발송 항목 일회성 폐기(전송 안 함).
    _purge_stale_pending_once()

    from src.token_refresh import ensure_valid_token
    try:
        ensure_valid_token()
    except Exception as e:
        logger.warning(f"토큰 검증 실패 (서버 시작은 계속): {e}")

    from apscheduler.schedulers.background import BackgroundScheduler
    scheduler = BackgroundScheduler(timezone="Asia/Seoul")
    # 01:00 계산(전송 보류, 작업 1~4h) → 11:00 큐 일괄 전송(전송 시각 고정)
    # 계산을 01시로 옮겨 11시 발송 시각에 스케줄러가 한가하도록 한다(발송 misfire 방지).
    scheduler.add_job(_daily_job, "cron", hour=1, minute=0, id="daily_pipeline", kwargs={"defer": True})
    # 발송 작업은 정각에 스케줄러가 잠깐 점유돼도 누락되지 않도록 misfire 허용시간(1h)과 coalesce를 둔다.
    scheduler.add_job(
        _send_job, "cron", hour=11, minute=0, id="daily_send",
        misfire_grace_time=3600, coalesce=True,
    )
    scheduler.add_job(_refresh_token_job, "cron", hour=0, minute=50, id="token_refresh")
    scheduler.add_job(_db_keepalive_job, "interval", minutes=30, id="db_keepalive")
    scheduler.start()
    logger.info("스케줄러: 01:00 계산(전송보류) / 11:00 일괄전송 / 00:50 토큰갱신 / 30분 DB keepalive 설정 완료")
    threading.Thread(target=_boot_catchup, daemon=True).start()


@app.route("/")
def index():
    with _lock:
        info = dict(last_run)
    return jsonify({
        "service": "키워드 & 카피 인사이트 자동화 시스템",
        "status": info["status"],
        "last_reviews_run": info["reviews"],
        "last_instagram_run": info["instagram"],
        "last_error": info["error"],
        "started_at": info["started_at"],
        "last_progress_at": info["last_progress_at"],
        "server_time_kst": _now_kst().strftime("%Y-%m-%d %H:%M:%S KST"),
    })


@app.route("/health")
def health():
    return jsonify({"ok": True})


RUN_SECRET = os.environ.get("RUN_SECRET", "")


@app.route("/run", methods=["POST"])
def manual_run():
    if RUN_SECRET:
        token = (request.headers.get("Authorization") or "").replace("Bearer ", "")
        if token != RUN_SECRET:
            return jsonify({"error": "unauthorized"}), 401

    with _lock:
        if last_run["status"] == "running":
            return jsonify({"message": "이미 실행 중입니다", "status": "already_running"}), 409

    body = request.get_json(silent=True) or {}
    no_chat = bool(body.get("no_chat"))
    t = threading.Thread(target=_daily_job, args=(no_chat,), daemon=True)
    t.start()
    msg = "파이프라인 실행 시작됨 (채널만)" if no_chat else "파이프라인 실행 시작됨"
    return jsonify({"message": msg, "status": "started"})


# 스케줄러는 import 시 1회 기동합니다. 다만:
#  - 테스트/CLI 도구가 server를 import 할 때(pytest 로드 또는 START_SCHEDULER=0)는 기동 안 함
#    → DB 초기화·토큰 검증 등 부작용 방지.
#  - gunicorn 다중 worker에서는 worker마다 중복 기동되므로, 단일 스케줄러를 위해
#    워커 수를 1로 유지(현재 배포 설정)하거나 START_SCHEDULER를 한 워커에만 부여하세요.
if os.environ.get("START_SCHEDULER", "1") != "0" and "pytest" not in sys.modules:
    _ensure_scheduler()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    logger.info(f"서버 시작: http://0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port)
