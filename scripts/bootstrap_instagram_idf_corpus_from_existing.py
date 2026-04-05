"""기존 인스타 누적 코퍼스(DB)를 IDF 코퍼스로 부트스트랩합니다.

입력: instagram_corpus 테이블 (DB)
출력: instagram_idf_corpus 테이블 (DB)

주의:
- doc_id가 `kowiki_`로 시작하는 행은 제외합니다.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="instagram_corpus -> instagram_idf_corpus 부트스트랩")
    p.add_argument("--rebuild", action="store_true", help="기존 IDF 코퍼스를 삭제 후 재생성")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    from src import db
    db.init_tables()

    if args.rebuild:
        db.execute("DELETE FROM instagram_idf_corpus")
        print("기존 IDF 코퍼스 삭제 완료")

    cols, rows = db.execute(
        "SELECT doc_id, account, timestamp, collected_at, tokens FROM instagram_corpus "
        "WHERE doc_id NOT LIKE 'kowiki_%%' AND tokens IS NOT NULL",
        fetch=True,
    )
    if not rows:
        print("입력 데이터 없음 (instagram_corpus 테이블)")
        return

    params = []
    for r in rows:
        doc_id, account, timestamp, collected_at, tokens = r
        tokens_doc = (tokens or "").strip()
        if not tokens_doc:
            continue
        params.append((doc_id, account or "", timestamp or "", collected_at or "", tokens_doc))

    if not params:
        print("부트스트랩할 tokens_doc가 없습니다.")
        return

    sql = """
        INSERT INTO instagram_idf_corpus (doc_id, account, timestamp, collected_at, tokens_doc)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (doc_id) DO UPDATE SET tokens_doc = EXCLUDED.tokens_doc
    """
    db.executemany(sql, params)
    print(f"부트스트랩 완료: {len(params)} docs -> instagram_idf_corpus (DB)")


if __name__ == "__main__":
    main()
