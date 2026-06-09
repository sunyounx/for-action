import io
import logging
import os
import subprocess
import sys
import threading
import traceback
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

KST = timezone(timedelta(hours=9))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("pipeline")

app = Flask(__name__)

# 06시 계산 파이프라인 최대 실행 시간(초). 작업이 1~4시간까지 걸릴 수 있어 6시간 여유.
PIPELINE_TIMEOUT_SEC = 6 * 3600

last_run = {"reviews": None, "instagram": None, "status": "idle", "error": None}
_lock = threading.Lock()
_scheduler_started = False


def _now_kst():
    return datetime.now(KST)


def _daily_job(no_chat=False, defer=False):
    """파이프라인 실행. defer=True면 Teams 전송을 즉시 하지 않고 큐(pending_teams)에 적재만 한다.

    스케줄: 06:00 계산(defer=True) → 11:00 _send_job이 큐를 일괄 전송.
    수동 /run은 defer=False(즉시 전송)이 기본.
    """
    with _lock:
        if last_run["status"] == "running":
            logger.info("이미 실행 중 — 건너뜀")
            return
        last_run["status"] = "running"
        last_run["error"] = None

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
                # 6시 계산 단계: 모든 Teams 전송을 큐에 적재만 하고, 11시 _send_job이 일괄 발송
                env["TEAMS_DEFER"] = "1"
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
            )
            stdout_lines = []
            for line in proc.stdout:
                line = line.rstrip("\n")
                stdout_lines.append(line)
                logger.info(f"[pipeline] {line}")
            # 계산이 1~4시간 걸릴 수 있으므로 넉넉히 6시간. 초과 시 자식 프로세스를 반드시 종료해
            # 좀비 프로세스가 계속 돌며 큐에 payload를 추가 적재하는 일을 막는다.
            try:
                proc.wait(timeout=PIPELINE_TIMEOUT_SEC)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=30)
                except Exception:
                    pass
                raise RuntimeError(
                    f"main.py 시간 초과({PIPELINE_TIMEOUT_SEC}s) — 프로세스를 강제 종료했습니다."
                )

            if proc.returncode != 0:
                raise RuntimeError(f"main.py exited with code {proc.returncode}")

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

    t = threading.Thread(target=_run, daemon=True)
    t.start()


def _send_job():
    """11:00 — 6시 계산 단계에서 큐(pending_teams)에 쌓아둔 Teams payload를 일괄 전송."""
    from src.notifier import flush_pending_teams
    try:
        n = flush_pending_teams()
        logger.info(f"[11시 전송] Teams 큐 일괄 전송 완료: {n}건")
    except Exception as e:
        logger.error(f"[11시 전송] 실패: {e}")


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


def _ensure_scheduler():
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    from src import db
    db.init_tables()

    from src.token_refresh import ensure_valid_token
    try:
        ensure_valid_token()
    except Exception as e:
        logger.warning(f"토큰 검증 실패 (서버 시작은 계속): {e}")

    from apscheduler.schedulers.background import BackgroundScheduler
    scheduler = BackgroundScheduler(timezone="Asia/Seoul")
    # 06:00 계산(전송 보류, 작업 1~4h) → 11:00 큐 일괄 전송(전송 시각 고정)
    scheduler.add_job(_daily_job, "cron", hour=6, minute=0, id="daily_pipeline", kwargs={"defer": True})
    scheduler.add_job(_send_job, "cron", hour=11, minute=0, id="daily_send")
    scheduler.add_job(_refresh_token_job, "cron", hour=5, minute=50, id="token_refresh")
    scheduler.add_job(_db_keepalive_job, "interval", minutes=30, id="db_keepalive")
    scheduler.start()
    logger.info("스케줄러: 06:00 계산(전송보류) / 11:00 일괄전송 / 05:50 토큰갱신 / 30분 DB keepalive 설정 완료")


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
