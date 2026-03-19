"""1회 실행: naver_shopping.txt로 reviews_tfidf_corpus.parquet 시드.

- corpus_data/naver_shopping.txt: 탭 구분, 2열(인덱스 1)이 리뷰 문장
- extract_keywords_cached로 토큰화 후 doc_id=naver_0, naver_1, ... 로 저장
- 기존 parquet 있으면 로드 후 append, doc_id 기준 dedupe(keep='first')
"""
from __future__ import annotations

import sys
from pathlib import Path

# 프로젝트 루트를 path에 추가
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.analyzer import extract_keywords_cached
from src.tfidf_corpus import (
    NAVER_SHOPPING_TXT,
    REVIEWS_CORPUS_PATH,
    _append_parquet_dedup,
)
from datetime import datetime


def main() -> None:
    if not NAVER_SHOPPING_TXT.exists():
        print(f"파일 없음: {NAVER_SHOPPING_TXT}")
        return

    rows = []
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(NAVER_SHOPPING_TXT, encoding="utf-8") as f:
        for i, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            text = parts[1].strip()
            if not text:
                continue
            tokens = extract_keywords_cached(text)
            if not tokens:
                continue
            rows.append(
                {
                    "doc_id": f"naver_{i}",
                    "date": "",
                    "created_at": "",
                    "collected_at": collected_at,
                    "tokens": " ".join(tokens),
                }
            )
            if (i + 1) % 10000 == 0:
                print(f"  ... {i + 1} lines")

    if not rows:
        print("추출된 문서 없음.")
        return

    import pandas as pd
    df = pd.DataFrame(rows)
    _append_parquet_dedup(REVIEWS_CORPUS_PATH, df, key_col="doc_id", keep="first")
    print(f"reviews corpus 시드 완료: {len(rows)} docs -> {REVIEWS_CORPUS_PATH}")


if __name__ == "__main__":
    main()
