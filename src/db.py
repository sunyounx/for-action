"""PostgreSQL database utilities for corpus/cache storage."""
from __future__ import annotations

import os
import psycopg2
import psycopg2.pool

_pool: psycopg2.pool.SimpleConnectionPool | None = None


def _get_pool() -> psycopg2.pool.SimpleConnectionPool:
    global _pool
    if _pool is None or _pool.closed:
        url = os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError("DATABASE_URL is not set")
        _pool = psycopg2.pool.SimpleConnectionPool(1, 5, url)
    return _pool


def _reset_pool():
    global _pool
    if _pool is not None:
        try:
            _pool.closeall()
        except Exception:
            pass
        _pool = None


def get_conn():
    conn = _get_pool().getconn()
    try:
        conn.cursor().execute("SELECT 1")
        conn.commit()
    except Exception:
        _get_pool().putconn(conn, close=True)
        _reset_pool()
        conn = _get_pool().getconn()
    return conn


def put_conn(conn):
    try:
        _get_pool().putconn(conn)
    except Exception:
        pass


def execute(sql: str, params=None, fetch: bool = False):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if fetch:
                cols = [d[0] for d in cur.description] if cur.description else []
                rows = cur.fetchall()
                conn.commit()
                return cols, rows
            conn.commit()
            return None
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        put_conn(conn)


def executemany(sql: str, params_list):
    if not params_list:
        return
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            from psycopg2.extras import execute_batch
            execute_batch(cur, sql, params_list, page_size=500)
            conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        put_conn(conn)


def init_tables():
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
