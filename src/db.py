"""PostgreSQL database utilities for corpus/cache storage."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

import psycopg2
import psycopg2.pool

logger = logging.getLogger("db")

_pool: psycopg2.pool.SimpleConnectionPool | None = None

_POOL_RECYCLE_SEC = 300
_RETRY_MAX = 3
_RETRY_BACKOFF_BASE = 1

_RETRYABLE = (psycopg2.OperationalError, psycopg2.InterfaceError)

_conn_created_at: dict[int, float] = {}


def _get_pool() -> psycopg2.pool.SimpleConnectionPool:
    global _pool
    if _pool is None or _pool.closed:
        url = os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError("DATABASE_URL is not set")
        _pool = psycopg2.pool.SimpleConnectionPool(
            1,
            5,
            url,
            keepalives=1,
            keepalives_idle=60,  # 300 → 60
            keepalives_interval=30,
            keepalives_count=5,
        )
    return _pool


def _reset_pool():
    global _pool
    if _pool is not None:
        try:
            _pool.closeall()
        except Exception:
            pass
        _pool = None
    _conn_created_at.clear()


def get_conn():
    pool = _get_pool()
    conn = pool.getconn()
    cid = id(conn)

    created = _conn_created_at.get(cid, 0)
    if created and (time.monotonic() - created) > _POOL_RECYCLE_SEC:
        logger.info("pool_recycle: 연결 %s 폐기 (%.0f초 경과)", cid, time.monotonic() - created)
        pool.putconn(conn, close=True)
        _conn_created_at.pop(cid, None)
        conn = pool.getconn()
        cid = id(conn)

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        conn.commit()
    except Exception:
        logger.warning("get_conn: 연결 헬스체크 실패 — 풀 리셋")
        pool.putconn(conn, close=True)
        _conn_created_at.pop(cid, None)
        _reset_pool()
        conn = _get_pool().getconn()
        cid = id(conn)

    if cid not in _conn_created_at:
        _conn_created_at[cid] = time.monotonic()

    return conn


def put_conn(conn):
    try:
        _get_pool().putconn(conn)
    except Exception as e:
        logger.warning("put_conn 실패: %s", e)


def _is_retryable(exc: Exception) -> bool:
    return isinstance(exc, _RETRYABLE)


def execute(sql: str, params=None, fetch: bool = False):
    last_exc: Exception | None = None
    for attempt in range(_RETRY_MAX):
        conn = None
        try:
            conn = get_conn()
            with conn.cursor() as cur:
                cur.execute(sql, params)
                if fetch:
                    cols = [d[0] for d in cur.description] if cur.description else []
                    rows = cur.fetchall()
                    conn.commit()
                    put_conn(conn)
                    return cols, rows
                conn.commit()
                put_conn(conn)
                return None
        except Exception as e:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
                put_conn(conn)
            if _is_retryable(e) and attempt < _RETRY_MAX - 1:
                wait = _RETRY_BACKOFF_BASE * (2 ** attempt)
                logger.warning("execute 재시도 %d/%d (%.1f초 대기): %s", attempt + 1, _RETRY_MAX, wait, e)
                _reset_pool()
                time.sleep(wait)
                last_exc = e
                continue
            raise

    raise last_exc  # type: ignore[misc]


def executemany(sql: str, params_list):
    if not params_list:
        return
    last_exc: Exception | None = None
    for attempt in range(_RETRY_MAX):
        conn = None
        try:
            conn = get_conn()
            with conn.cursor() as cur:
                from psycopg2.extras import execute_batch
                execute_batch(cur, sql, params_list, page_size=500)
                conn.commit()
                put_conn(conn)
                return
        except Exception as e:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
                put_conn(conn)
            if _is_retryable(e) and attempt < _RETRY_MAX - 1:
                wait = _RETRY_BACKOFF_BASE * (2 ** attempt)
                logger.warning("executemany 재시도 %d/%d (%.1f초 대기): %s", attempt + 1, _RETRY_MAX, wait, e)
                _reset_pool()
                time.sleep(wait)
                last_exc = e
                continue
            raise

    raise last_exc  # type: ignore[misc]


def init_tables():
    # DATABASE_URL 미설정 환경(로컬 csv 실행, /health 등)에서는 DB 초기화를 건너뜁니다.
    # (코퍼스 누적·임베딩 등 DB 의존 기능은 비활성화되지만, 파이프라인 핵심 경로는 계속 동작)
    if not os.getenv("DATABASE_URL"):
        logger.warning("DATABASE_URL 미설정 — DB 초기화를 건너뜁니다 (csv 로컬 실행/health는 계속 진행).")
        return
    ddl = """
    CREATE TABLE IF NOT EXISTS reviews_corpus (
        doc_id TEXT NOT NULL,
        brand_id TEXT NOT NULL DEFAULT '',
        date TEXT,
        created_at TEXT,
        collected_at TEXT,
        tokens TEXT,
        PRIMARY KEY (brand_id, doc_id)
    );
    CREATE INDEX IF NOT EXISTS idx_reviews_corpus_collected ON reviews_corpus(collected_at);

    CREATE TABLE IF NOT EXISTS instagram_corpus (
        doc_id TEXT PRIMARY KEY,
        account TEXT,
        timestamp TEXT,
        collected_at TEXT,
        tokens TEXT
    );

    CREATE TABLE IF NOT EXISTS instagram_idf_corpus (
        doc_id TEXT PRIMARY KEY,
        account TEXT,
        timestamp TEXT,
        collected_at TEXT,
        tokens_doc TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_insta_idf_collected ON instagram_idf_corpus(collected_at);

    CREATE TABLE IF NOT EXISTS phrase_vectors (
        id SERIAL PRIMARY KEY,
        data BYTEA
    );

    CREATE TABLE IF NOT EXISTS shown_expressions (
        id SERIAL PRIMARY KEY,
        expression TEXT NOT NULL,
        date TEXT
    );

    CREATE TABLE IF NOT EXISTS reviews_cache (
        cache_key TEXT PRIMARY KEY,
        updated_at TEXT,
        row_count INTEGER,
        data BYTEA
    );

    CREATE TABLE IF NOT EXISTS insta_cache (
        cache_key TEXT PRIMARY KEY,
        data BYTEA,
        updated_at TEXT
    );

    CREATE TABLE IF NOT EXISTS pending_teams (
        id SERIAL PRIMARY KEY,
        webhook_url TEXT NOT NULL,
        payload TEXT NOT NULL,
        label TEXT,
        created_at TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        claimed_at TEXT
    );
    ALTER TABLE pending_teams ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'pending';
    ALTER TABLE pending_teams ADD COLUMN IF NOT EXISTS claimed_at TEXT;
    CREATE INDEX IF NOT EXISTS idx_pending_teams_status ON pending_teams(status, id);

    CREATE TABLE IF NOT EXISTS slack_threads (
        channel TEXT PRIMARY KEY,
        ts TEXT NOT NULL,
        day TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS app_secrets (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT
    );
    """
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(ddl)
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        put_conn(conn)


# ---------------------------------------------------------------------------
# app_secrets: 런타임에 갱신되는 자격증명(예: Instagram 장기 토큰) 영속화
# ---------------------------------------------------------------------------

_SECRETS_TABLE_READY = False

_SECRETS_DDL = """
CREATE TABLE IF NOT EXISTS app_secrets (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT
);
"""


def _ensure_secrets_table():
    """init_tables()를 거치지 않는 진입점(배치 스크립트 등)에서도 동작하도록 보장."""
    global _SECRETS_TABLE_READY
    if _SECRETS_TABLE_READY:
        return
    execute(_SECRETS_DDL)
    _SECRETS_TABLE_READY = True


def get_secret(key: str) -> str | None:
    """DB에 저장된 값을 읽습니다. DATABASE_URL 미설정 환경에서는 None."""
    if not os.getenv("DATABASE_URL"):
        return None
    _ensure_secrets_table()
    result = execute("SELECT value FROM app_secrets WHERE key = %s", (key,), fetch=True)
    if not result:
        return None
    _cols, rows = result
    if not rows:
        return None
    value = (rows[0][0] or "").strip()
    return value or None


def set_secret(key: str, value: str) -> bool:
    """값을 upsert 합니다. DATABASE_URL 미설정 환경에서는 저장하지 않고 False."""
    if not os.getenv("DATABASE_URL"):
        logger.warning("DATABASE_URL 미설정 — app_secrets에 %s 저장을 건너뜁니다.", key)
        return False
    _ensure_secrets_table()
    execute(
        """
        INSERT INTO app_secrets (key, value, updated_at)
        VALUES (%s, %s, %s)
        ON CONFLICT (key) DO UPDATE
            SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at
        """,
        (key, value, datetime.now(timezone.utc).isoformat()),
    )
    return True
