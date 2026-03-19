"""기존 인스타 누적 코퍼스를 IDF 코퍼스로 부트스트랩합니다.

입력:
- data/instagram_tfidf_corpus.parquet (columns: doc_id, tokens, ...)

출력:
- data/instagram_idf_corpus_tokens.parquet (columns: doc_id, tokens_doc, ...)

주의:
- 과거에 kowiki seed를 섞어둔 적이 있다면 doc_id가 `kowiki_`로 시작하는 행은 제외합니다.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd


# 프로젝트 루트를 path에 추가
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="instagram_tfidf_corpus -> instagram_idf_corpus_tokens 부트스트랩")
    p.add_argument("--rebuild", action="store_true", help="기존 IDF 코퍼스를 삭제 후 재생성")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    from src.tfidf_corpus import (
        INSTAGRAM_CORPUS_PATH,
        INSTAGRAM_IDF_CORPUS_PATH,
        _append_parquet_dedup,
    )

    if not INSTAGRAM_CORPUS_PATH.exists():
        print(f"입력 파일 없음: {INSTAGRAM_CORPUS_PATH}")
        return

    if args.rebuild and INSTAGRAM_IDF_CORPUS_PATH.exists():
        try:
            INSTAGRAM_IDF_CORPUS_PATH.unlink()
        except Exception:
            pass

    df = pd.read_parquet(INSTAGRAM_CORPUS_PATH)
    if df.empty or "doc_id" not in df.columns or "tokens" not in df.columns:
        print(f"입력 Parquet 형식 불일치: {INSTAGRAM_CORPUS_PATH}")
        return

    # kowiki_* 제거
    doc_id = df["doc_id"].astype(str)
    df = df[~doc_id.str.startswith("kowiki_")].copy()
    df["tokens_doc"] = df["tokens"].fillna("").astype(str)
    df["doc_id"] = df["doc_id"].astype(str)

    out = df[["doc_id", "tokens_doc"]].copy()
    out = out[out["tokens_doc"].str.strip().astype(bool)]
    if out.empty:
        print("부트스트랩할 tokens_doc가 없습니다.")
        return

    _append_parquet_dedup(INSTAGRAM_IDF_CORPUS_PATH, out, key_col="doc_id", keep="last")
    print(f"부트스트랩 완료: {len(out)} docs -> {INSTAGRAM_IDF_CORPUS_PATH}")


if __name__ == "__main__":
    main()

