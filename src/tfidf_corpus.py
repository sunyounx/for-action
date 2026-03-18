from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.analyzer import extract_keywords_cached
from src.config import BASE_DIR

# Corpus paths (A-A: tokenized-only, separated)
DATA_DIR = BASE_DIR / "data"
INSTAGRAM_CORPUS_PATH = DATA_DIR / "instagram_tfidf_corpus.parquet"
REVIEWS_CORPUS_PATH = DATA_DIR / "reviews_tfidf_corpus.parquet"


def _append_parquet_dedup(path: Path, new_df: pd.DataFrame, key_col: str, keep: str = "last") -> pd.DataFrame:
    """Append rows into a Parquet file and deduplicate by key_col."""
    if new_df.empty:
        return new_df
    DATA_DIR.mkdir(exist_ok=True)

    if path.exists():
        try:
            prev = pd.read_parquet(path)
        except Exception:
            prev = pd.DataFrame()
        merged = pd.concat([prev, new_df], ignore_index=True) if not prev.empty else new_df
    else:
        merged = new_df

    if key_col in merged.columns:
        merged = merged.drop_duplicates(subset=[key_col], keep=keep)
    merged.to_parquet(path, index=False)
    return merged


def _stable_text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def update_instagram_corpus(posts_df_with_content: pd.DataFrame) -> Path:
    """Update Instagram TF-IDF corpus with tokenized documents per media_id.

    Expects columns: media_id, content_text (and optionally account, timestamp).
    Stores: doc_id, account, timestamp, collected_at, tokens
    """
    if posts_df_with_content is None or posts_df_with_content.empty:
        return INSTAGRAM_CORPUS_PATH
    if "media_id" not in posts_df_with_content.columns or "content_text" not in posts_df_with_content.columns:
        return INSTAGRAM_CORPUS_PATH

    # Reuse the exact same exclusion logic as instagram_keywords
    from src.instagram_keywords import _load_keyword_exclude, _tokenizer

    exclude = _load_keyword_exclude()
    rows = []
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for _, r in posts_df_with_content.iterrows():
        media_id = str(r.get("media_id", "") or "").strip()
        if not media_id:
            continue
        text = str(r.get("content_text", "") or "")
        tokens = _tokenizer(text, exclude=exclude)
        if not tokens:
            continue
        rows.append(
            {
                "doc_id": media_id,
                "account": str(r.get("account", "") or ""),
                "timestamp": str(r.get("timestamp", "") or ""),
                "collected_at": collected_at,
                "tokens": " ".join(tokens),
            }
        )

    if not rows:
        return INSTAGRAM_CORPUS_PATH
    df = pd.DataFrame(rows)
    _append_parquet_dedup(INSTAGRAM_CORPUS_PATH, df, key_col="doc_id", keep="last")
    return INSTAGRAM_CORPUS_PATH


def update_reviews_corpus(reviews_df: pd.DataFrame) -> Path:
    """Update Reviews TF-IDF corpus with tokenized documents per review."""
    if reviews_df is None or reviews_df.empty:
        return REVIEWS_CORPUS_PATH
    if "content" not in reviews_df.columns:
        return REVIEWS_CORPUS_PATH

    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def get_doc_id(row) -> str:
        for k in ("review_id", "id"):
            v = row.get(k, None)
            if v is not None and str(v).strip():
                return str(v).strip()
        created_at = str(row.get("created_at", "") or "")
        content = str(row.get("content", "") or "")
        return f"hash_{_stable_text_hash(created_at + '|' + content)}"

    rows = []
    for _, r in reviews_df.iterrows():
        content = str(r.get("content", "") or "")
        if not content.strip():
            continue
        tokens = extract_keywords_cached(content)
        if not tokens:
            continue
        rows.append(
            {
                "doc_id": get_doc_id(r),
                "date": str(r.get("date", "") or ""),
                "created_at": str(r.get("created_at", "") or ""),
                "collected_at": collected_at,
                "tokens": " ".join(tokens),
            }
        )

    if not rows:
        return REVIEWS_CORPUS_PATH
    df = pd.DataFrame(rows)
    _append_parquet_dedup(REVIEWS_CORPUS_PATH, df, key_col="doc_id", keep="last")
    return REVIEWS_CORPUS_PATH


_insta_tokens_cache: list[str] | None = None
_insta_tokens_mtime: float = 0.0
_review_tokens_cache: list[str] | None = None
_review_tokens_mtime: float = 0.0


def load_instagram_corpus_tokens() -> list[str]:
    """Load tokenized docs from instagram corpus (tokens column)."""
    global _insta_tokens_cache, _insta_tokens_mtime
    if not INSTAGRAM_CORPUS_PATH.exists():
        return []
    mtime = INSTAGRAM_CORPUS_PATH.stat().st_mtime
    if _insta_tokens_cache is not None and mtime == _insta_tokens_mtime:
        return _insta_tokens_cache
    df = pd.read_parquet(INSTAGRAM_CORPUS_PATH)
    tokens = df["tokens"].dropna().astype(str).tolist() if "tokens" in df.columns else []
    _insta_tokens_cache = tokens
    _insta_tokens_mtime = mtime
    return tokens


def load_reviews_corpus_tokens() -> list[str]:
    """Load tokenized docs from reviews corpus (tokens column)."""
    global _review_tokens_cache, _review_tokens_mtime
    if not REVIEWS_CORPUS_PATH.exists():
        return []
    mtime = REVIEWS_CORPUS_PATH.stat().st_mtime
    if _review_tokens_cache is not None and mtime == _review_tokens_mtime:
        return _review_tokens_cache
    df = pd.read_parquet(REVIEWS_CORPUS_PATH)
    tokens = df["tokens"].dropna().astype(str).tolist() if "tokens" in df.columns else []
    _review_tokens_cache = tokens
    _review_tokens_mtime = mtime
    return tokens

