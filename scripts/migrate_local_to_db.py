"""일회성 마이그레이션: data/ 폴더의 기존 Parquet/pickle/JSON 파일을 PostgreSQL DB로 import.

이미 DB에 데이터가 있으면 upsert(중복 무시)로 안전하게 병합됩니다.
실행: python scripts/migrate_local_to_db.py
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
from src import db
from src.config import BASE_DIR

DATA_DIR = BASE_DIR / "data"


def migrate_reviews_corpus():
    patterns = list(DATA_DIR.glob("reviews_tfidf_corpus*.parquet"))
    if not patterns:
        print("[reviews_corpus] 로컬 파일 없음 — 건너뜀")
        return
    for p in patterns:
        brand_id = ""
        stem = p.stem.replace("reviews_tfidf_corpus", "")
        if stem.startswith("_"):
            brand_id = stem[1:]
        df = pd.read_parquet(p)
        if df.empty:
            continue
        params = []
        for _, r in df.iterrows():
            params.append((
                str(r.get("doc_id", "")),
                brand_id,
                str(r.get("date", "") or ""),
                str(r.get("created_at", "") or ""),
                str(r.get("collected_at", "") or ""),
                str(r.get("tokens", "") or ""),
            ))
        sql = """
            INSERT INTO reviews_corpus (doc_id, brand_id, date, created_at, collected_at, tokens)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (brand_id, doc_id) DO NOTHING
        """
        db.executemany(sql, params)
        print(f"[reviews_corpus] {p.name} → {len(params)}건 import (brand={brand_id!r})")


def migrate_instagram_corpus():
    p = DATA_DIR / "instagram_tfidf_corpus.parquet"
    if not p.exists():
        print("[instagram_corpus] 로컬 파일 없음 — 건너뜀")
        return
    df = pd.read_parquet(p)
    if df.empty:
        return
    params = []
    for _, r in df.iterrows():
        params.append((
            str(r.get("doc_id", "")),
            str(r.get("account", "") or ""),
            str(r.get("timestamp", "") or ""),
            str(r.get("collected_at", "") or ""),
            str(r.get("tokens", "") or ""),
        ))
    sql = """
        INSERT INTO instagram_corpus (doc_id, account, timestamp, collected_at, tokens)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (doc_id) DO NOTHING
    """
    db.executemany(sql, params)
    print(f"[instagram_corpus] {len(params)}건 import")


def migrate_instagram_idf_corpus():
    p = DATA_DIR / "instagram_idf_corpus_tokens.parquet"
    if not p.exists():
        print("[instagram_idf_corpus] 로컬 파일 없음 — 건너뜀")
        return
    df = pd.read_parquet(p)
    if df.empty:
        return
    params = []
    for _, r in df.iterrows():
        params.append((
            str(r.get("doc_id", "")),
            str(r.get("account", "") or ""),
            str(r.get("timestamp", "") or ""),
            str(r.get("collected_at", "") or ""),
            str(r.get("tokens_doc", "") or ""),
        ))
    sql = """
        INSERT INTO instagram_idf_corpus (doc_id, account, timestamp, collected_at, tokens_doc)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (doc_id) DO NOTHING
    """
    db.executemany(sql, params)
    print(f"[instagram_idf_corpus] {len(params)}건 import")


def migrate_phrase_vectors():
    p = DATA_DIR / "phrase_vectors.pkl"
    if not p.exists():
        print("[phrase_vectors] 로컬 파일 없음 — 건너뜀")
        return
    cols, rows = db.execute("SELECT COUNT(*) FROM phrase_vectors", fetch=True)
    if rows and rows[0][0] > 0:
        print("[phrase_vectors] DB에 이미 데이터 있음 — 건너뜀")
        return
    with open(p, "rb") as f:
        data = pickle.load(f)
    blob = pickle.dumps(data)
    db.execute("INSERT INTO phrase_vectors (data) VALUES (%s)", (blob,))
    n = len(data.get("phrases", []))
    print(f"[phrase_vectors] {n}개 어구 import")


def migrate_shown_expressions():
    p = DATA_DIR / "shown_expressions.json"
    if not p.exists():
        print("[shown_expressions] 로컬 파일 없음 — 건너뜀")
        return
    with open(p, "r", encoding="utf-8") as f:
        items = json.load(f)
    if not items:
        return
    cols, rows = db.execute("SELECT COUNT(*) FROM shown_expressions", fetch=True)
    if rows and rows[0][0] > 0:
        print("[shown_expressions] DB에 이미 데이터 있음 — 건너뜀")
        return
    params = [(it.get("expression", ""), it.get("date", "")) for it in items]
    db.executemany(
        "INSERT INTO shown_expressions (expression, date) VALUES (%s, %s)",
        params,
    )
    print(f"[shown_expressions] {len(params)}건 import")


def migrate_reviews_cache():
    patterns = list(DATA_DIR.glob("reviews_cache*.parquet"))
    if not patterns:
        print("[reviews_cache] 로컬 파일 없음 — 건너뜀")
        return
    for p in patterns:
        meta_path = p.with_suffix("").with_name(p.stem.replace("cache", "meta") + ".json")
        cache_key = "__default__"
        stem = p.stem.replace("reviews_cache", "")
        if stem.startswith("_"):
            cache_key = stem[1:]
        df = pd.read_parquet(p)
        blob = pickle.dumps(df)
        updated_at = ""
        row_count = len(df)
        if meta_path.exists():
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
            updated_at = meta.get("updated_at", "")
            row_count = meta.get("row_count", row_count)
        db.execute(
            """INSERT INTO reviews_cache (cache_key, updated_at, row_count, data)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (cache_key) DO NOTHING""",
            (cache_key, updated_at, row_count, blob),
        )
        print(f"[reviews_cache] {p.name} → {row_count}건 import (key={cache_key!r})")


def migrate_insta_cache():
    p = DATA_DIR / "insta_cache.parquet"
    if not p.exists():
        print("[insta_cache] 로컬 파일 없음 — 건너뜀")
        return
    cols, rows = db.execute(
        "SELECT COUNT(*) FROM insta_cache WHERE cache_key = %s",
        ("__default__",), fetch=True,
    )
    if rows and rows[0][0] > 0:
        print("[insta_cache] DB에 이미 데이터 있음 — 건너뜀")
        return
    df = pd.read_parquet(p)
    blob = pickle.dumps(df)
    db.execute(
        """INSERT INTO insta_cache (cache_key, data, updated_at)
           VALUES (%s, %s, %s)""",
        ("__default__", blob, ""),
    )
    print(f"[insta_cache] {len(df)}건 import")


def main():
    db.init_tables()
    print("=== 로컬 파일 → PostgreSQL DB 마이그레이션 ===\n")
    migrate_reviews_corpus()
    migrate_instagram_corpus()
    migrate_instagram_idf_corpus()
    migrate_phrase_vectors()
    migrate_shown_expressions()
    migrate_reviews_cache()
    migrate_insta_cache()
    print("\n=== 완료 ===")


if __name__ == "__main__":
    main()
