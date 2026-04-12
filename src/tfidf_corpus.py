from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.analyzer import extract_keywords_cached
from src.config import BASE_DIR, INSTAGRAM_IDF_MAX_DOCS, REVIEWS_CORPUS_MAX_DOCS
from src import db

DATA_DIR = BASE_DIR / "data"
INSTAGRAM_CORPUS_PATH = DATA_DIR / "instagram_tfidf_corpus.parquet"
INSTAGRAM_IDF_CORPUS_PATH = DATA_DIR / "instagram_idf_corpus_tokens.parquet"
REVIEWS_CORPUS_PATH = DATA_DIR / "reviews_tfidf_corpus.parquet"

CORPUS_DATA_DIR = BASE_DIR / "corpus_data"
NAVER_SHOPPING_TXT = CORPUS_DATA_DIR / "naver_shopping.txt"
KOWIKI_XML = CORPUS_DATA_DIR / "kowiki-latest-pages-articles.xml.bz2"


def reviews_tfidf_corpus_path(brand_id: str | None = None) -> Path:
    if brand_id:
        return DATA_DIR / f"reviews_tfidf_corpus_{brand_id}.parquet"
    return REVIEWS_CORPUS_PATH


def _stable_text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def _enforce_max_docs_db(table: str, max_docs: int, ts_col: str = "collected_at"):
    if max_docs <= 0:
        return
    cols, rows = db.execute(f"SELECT COUNT(*) FROM {table}", fetch=True)
    count = rows[0][0] if rows else 0
    if count <= max_docs:
        return
    excess = count - max_docs
    db.execute(
        f"DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table} ORDER BY {ts_col} ASC NULLS FIRST LIMIT %s)",
        (excess,),
    )


def update_instagram_corpus(posts_df_with_content: pd.DataFrame) -> Path:
    if posts_df_with_content is None or posts_df_with_content.empty:
        return INSTAGRAM_CORPUS_PATH
    if "media_id" not in posts_df_with_content.columns or "content_text" not in posts_df_with_content.columns:
        return INSTAGRAM_CORPUS_PATH

    from src.instagram_keywords import _load_keyword_exclude, _tokenizer

    exclude = _load_keyword_exclude()
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params = []
    for _, r in posts_df_with_content.iterrows():
        media_id = str(r.get("media_id", "") or "").strip()
        if not media_id:
            continue
        text = str(r.get("content_text", "") or "")
        tokens = _tokenizer(text, exclude=exclude)
        if not tokens:
            continue
        params.append((
            media_id,
            str(r.get("account", "") or ""),
            str(r.get("timestamp", "") or ""),
            collected_at,
            " ".join(tokens),
        ))

    if not params:
        return INSTAGRAM_CORPUS_PATH

    sql = """
        INSERT INTO instagram_corpus (doc_id, account, timestamp, collected_at, tokens)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (doc_id) DO UPDATE SET
            account = EXCLUDED.account,
            timestamp = EXCLUDED.timestamp,
            collected_at = EXCLUDED.collected_at,
            tokens = EXCLUDED.tokens
    """
    db.executemany(sql, params)
    return INSTAGRAM_CORPUS_PATH


def update_instagram_idf_corpus(posts_df_with_content: pd.DataFrame) -> Path:
    if posts_df_with_content is None or posts_df_with_content.empty:
        return INSTAGRAM_IDF_CORPUS_PATH
    if "media_id" not in posts_df_with_content.columns or "content_text" not in posts_df_with_content.columns:
        return INSTAGRAM_IDF_CORPUS_PATH

    from src.instagram_keywords import _load_keyword_exclude, _tokenizer

    exclude = _load_keyword_exclude()
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params = []
    for _, r in posts_df_with_content.iterrows():
        media_id = str(r.get("media_id", "") or "").strip()
        if not media_id:
            continue
        text = str(r.get("content_text", "") or "")
        tokens = _tokenizer(text, exclude=exclude)
        if not tokens:
            continue
        params.append((
            media_id,
            str(r.get("account", "") or ""),
            str(r.get("timestamp", "") or ""),
            collected_at,
            " ".join(tokens),
        ))

    if not params:
        return INSTAGRAM_IDF_CORPUS_PATH

    sql = """
        INSERT INTO instagram_idf_corpus (doc_id, account, timestamp, collected_at, tokens_doc)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (doc_id) DO UPDATE SET
            account = EXCLUDED.account,
            timestamp = EXCLUDED.timestamp,
            collected_at = EXCLUDED.collected_at,
            tokens_doc = EXCLUDED.tokens_doc
    """
    db.executemany(sql, params)
    _enforce_max_docs_db("instagram_idf_corpus", INSTAGRAM_IDF_MAX_DOCS, ts_col="collected_at")
    return INSTAGRAM_IDF_CORPUS_PATH


def update_reviews_corpus(reviews_df: pd.DataFrame, brand_id: str | None = None) -> Path:
    path = reviews_tfidf_corpus_path(brand_id)
    if reviews_df is None or reviews_df.empty:
        return path
    if "content" not in reviews_df.columns:
        return path

    bid = brand_id or ""
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def get_doc_id(row) -> str:
        for k in ("review_id", "id"):
            v = row.get(k, None)
            if v is not None and str(v).strip():
                return str(v).strip()
        created_at_val = str(row.get("created_at", "") or "")
        content_val = str(row.get("content", "") or "")
        return f"hash_{_stable_text_hash(created_at_val + '|' + content_val)}"

    params = []
    for _, r in reviews_df.iterrows():
        content = str(r.get("content", "") or "")
        if not content.strip():
            continue
        tokens = extract_keywords_cached(content)
        if not tokens:
            continue
        params.append((
            get_doc_id(r),
            bid,
            str(r.get("date", "") or ""),
            str(r.get("created_at", "") or ""),
            collected_at,
            " ".join(tokens),
        ))

    if not params:
        return path

    sql = """
        INSERT INTO reviews_corpus (doc_id, brand_id, date, created_at, collected_at, tokens)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (brand_id, doc_id) DO UPDATE SET
            date = EXCLUDED.date,
            created_at = EXCLUDED.created_at,
            collected_at = EXCLUDED.collected_at,
            tokens = EXCLUDED.tokens
    """
    db.executemany(sql, params)
    _enforce_max_docs_db_brand("reviews_corpus", REVIEWS_CORPUS_MAX_DOCS, bid)
    return path


def _enforce_max_docs_db_brand(table: str, max_docs: int, brand_id: str):
    if max_docs <= 0:
        return
    cols, rows = db.execute(
        f"SELECT COUNT(*) FROM {table} WHERE brand_id = %s", (brand_id,), fetch=True
    )
    count = rows[0][0] if rows else 0
    if count <= max_docs:
        return
    excess = count - max_docs
    db.execute(
        f"DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table} WHERE brand_id = %s ORDER BY collected_at ASC NULLS FIRST LIMIT %s)",
        (brand_id, excess),
    )


_insta_tokens_cache: list[str] | None = None
_review_tokens_cache: list[str] | None = None
_review_tokens_by_brand: dict[str, list[str]] = {}


def load_instagram_corpus_tokens() -> list[str]:
    global _insta_tokens_cache
    try:
        cols, rows = db.execute(
            "SELECT tokens FROM instagram_corpus WHERE tokens IS NOT NULL", fetch=True
        )
        _insta_tokens_cache = [r[0] for r in rows]
        return _insta_tokens_cache
    except Exception as e:
        print(f"  [Corpus] instagram_corpus 로드 실패: {e}")
        return []


def load_reviews_corpus_tokens(brand_id: str | None = None) -> list[str]:
    global _review_tokens_cache, _review_tokens_by_brand
    bid = brand_id or ""
    try:
        cols, rows = db.execute(
            "SELECT tokens FROM reviews_corpus WHERE brand_id = %s AND tokens IS NOT NULL",
            (bid,),
            fetch=True,
        )
        tokens = [r[0] for r in rows]
        if brand_id:
            _review_tokens_by_brand[brand_id] = tokens
        else:
            _review_tokens_cache = tokens
        return tokens
    except Exception as e:
        print(f"  [Corpus] reviews_corpus 로드 실패: {e}")
        return []


def load_reviews_corpus_df(brand_id: str | None = None, exclude_doc_ids: set[str] | None = None) -> pd.DataFrame:
    bid = brand_id or ""
    try:
        cols, rows = db.execute(
            "SELECT doc_id, tokens FROM reviews_corpus WHERE brand_id = %s AND tokens IS NOT NULL",
            (bid,),
            fetch=True,
        )
        if not rows:
            return pd.DataFrame(columns=["doc_id", "tokens"])
        df = pd.DataFrame(rows, columns=["doc_id", "tokens"])
        df["doc_id"] = df["doc_id"].astype(str).str.strip()
        if exclude_doc_ids:
            df = df[~df["doc_id"].isin(exclude_doc_ids)]
        return df
    except Exception as e:
        print(f"  [Corpus] reviews_corpus_df 로드 실패: {e}")
        return pd.DataFrame(columns=["doc_id", "tokens"])
