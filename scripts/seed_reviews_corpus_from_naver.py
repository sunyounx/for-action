"""1회 실행: naver_shopping.txt로 reviews corpus DB 시드.

- corpus_data/naver_shopping.txt: 탭 구분, 2열(인덱스 1)이 리뷰 문장
- extract_keywords_cached로 토큰화 후 doc_id=naver_0, naver_1, ... 로 저장
- DB upsert (doc_id 기준 dedupe)
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.analyzer import extract_keywords_cached
from src.tfidf_corpus import NAVER_SHOPPING_TXT
from src import db
from datetime import datetime


def main() -> None:
    db.init_tables()

    if not NAVER_SHOPPING_TXT.exists():
        print(f"파일 없음: {NAVER_SHOPPING_TXT}")
        return

    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params = []
    for i, line in enumerate(open(NAVER_SHOPPING_TXT, encoding="utf-8")):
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
        params.append((
            f"naver_{i}",
            "",
            "",
            "",
            collected_at,
            " ".join(tokens),
        ))
        if (i + 1) % 10000 == 0:
            print(f"  ... {i + 1} lines")

    if not params:
        print("추출된 문서 없음.")
        return

    sql = """
        INSERT INTO reviews_corpus (doc_id, brand_id, date, created_at, collected_at, tokens)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (brand_id, doc_id) DO UPDATE SET
            collected_at = EXCLUDED.collected_at,
            tokens = EXCLUDED.tokens
    """
    db.executemany(sql, params)
    print(f"reviews corpus 시드 완료: {len(params)} docs -> DB")


if __name__ == "__main__":
    main()
