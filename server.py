import io
import os
import sys
import threading
import traceback
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

KST = timezone(timedelta(hours=9))

app = Flask(__name__)

last_run = {"reviews": None, "instagram": None, "status": "idle", "error": None}
_lock = threading.Lock()
_scheduler_started = False


def _now_kst():
    return datetime.now(KST)


def _run_pipeline():
    from src import db
    db.init_tables()

    from src.data_loader import load_data, filter_by_date, summarize
    from src.preprocessor import preprocess
    from src.analyzer import run_analysis, extract_review_phrases, daily_unusual_keywords
    from src.copy_generator import generate_copies, extract_special_expressions
    from src.config import (
        PIPELINE_BRANDS,
        TEAMS_WEBHOOK_URL,
    )
    from src.notifier import send_to_teams, send_error_to_teams
    from src import embedding_store
    from src.tfidf_corpus import update_reviews_corpus

    old_argv = sys.argv[:]
    try:
        sys.argv = ["main.py", "--source", "sheets", "--yesterday"]
        from importlib import reload
        import main as main_mod
        reload(main_mod)
        main_mod.main()
    finally:
        sys.argv = old_argv


def _daily_job():
    acquired = False
    with _lock:
        if last_run["status"] == "running":
            print("  [스케줄러] 이미 실행 중 — 건너뜀")
            return
        last_run["status"] = "running"
        last_run["error"] = None
        acquired = True

    print(f"\n{'='*60}")
    print(f"  스케줄 실행 시작: {_now_kst().strftime('%Y-%m-%d %H:%M:%S KST')}")
    print(f"{'='*60}")

    try:
        _run_pipeline()

        with _lock:
            now = _now_kst().isoformat()
            last_run["reviews"] = now
            last_run["instagram"] = now
            last_run["status"] = "success"
            last_run["error"] = None
        print(f"\n  스케줄 실행 완료: {_now_kst().strftime('%Y-%m-%d %H:%M:%S KST')}")

    except Exception as e:
        tb = traceback.format_exc()
        print(f"\n[스케줄 오류]\n{tb}")
        with _lock:
            last_run["status"] = "error"
            last_run["error"] = str(e)


def _ensure_scheduler():
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    from src import db
    db.init_tables()

    from apscheduler.schedulers.background import BackgroundScheduler
    scheduler = BackgroundScheduler(timezone="Asia/Seoul")
    scheduler.add_job(_daily_job, "cron", hour=10, minute=0, id="daily_pipeline")
    scheduler.start()
    print(f"  [스케줄러] 매일 오전 10시(KST) 자동 실행 설정 완료")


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
        last_run["status"] = "running"

    t = threading.Thread(target=_daily_job, daemon=True)
    t.start()
    return jsonify({"message": "파이프라인 실행 시작됨", "status": "started"})


_ensure_scheduler()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"  [서버] http://0.0.0.0:{port} 에서 시작")
    app.run(host="0.0.0.0", port=port)
