"""인스타 TF-IDF IDF용 캐시를 미리 생성합니다.

- 입력: `corpus_data/미용과_패션.csv`의 `발화` 컬럼만 사용
- wiki(kowiki) 코퍼스는 사용하지 않습니다.
- 생성물:
  - data/instagram_idf_source_raw.parquet
  - data/instagram_idf_corpus_tokens.parquet
  - data/instagram_idf_cache_meta.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


# 프로젝트 루트를 path에 추가
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="인스타 IDF 캐시를 미리 생성")
    p.add_argument(
        "--rebuild",
        action="store_true",
        help="기존 캐시를 삭제하고 전체 재생성",
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()
    from src.instagram_keywords import build_instagram_idf_cache

    print("IDF 캐시 생성 시작...")
    stats = build_instagram_idf_cache(force_rebuild=args.rebuild)
    print(f"완료. raw_texts={stats['raw_texts_count']} token_docs={stats['token_docs_count']}")


if __name__ == "__main__":
    main()

