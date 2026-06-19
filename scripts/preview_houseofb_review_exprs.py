"""houseofb 리뷰 인상표현 → 인스타 카드 통합 검증 (무발송).

실제 Teams로 전송하지 않고, 그저께(date_offset=2) 리뷰에서 인상표현을 추출하고
인스타 카드(JSON)에 어떻게 들어가는지 그대로 출력합니다.
"""
import io
import json
import sys

import pandas as pd

if not isinstance(sys.stdout, io.TextIOWrapper) or sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True)

from src.config import PIPELINE_BRANDS
from src.notifier import build_instagram_daily_insights_card
from main import _compute_review_expressions_for_brand


class Args:
    source = "sheets"
    force_refresh = True
    all = False
    date = None
    yesterday = False
    today_only = False


# 검증용: `python scripts/preview_houseofb_review_exprs.py 2026-06-18` 처럼
# 날짜를 직접 지정하면 해당 날짜 리뷰로 미리보기 (운영 로직은 그저께 자동).
_DATE_OVERRIDE = sys.argv[1] if len(sys.argv) > 1 else None


def main():
    brand = next((b for b in PIPELINE_BRANDS if b["id"] == "houseofb"), None)
    if not brand:
        raise SystemExit("houseofb 브랜드 설정을 찾을 수 없습니다 (PIPELINE_BRANDS_JSON 확인).")

    print("=== 브랜드 설정 ===")
    print(json.dumps({
        "id": brand["id"],
        "name": brand["name"],
        "google_sheets_url": brand.get("google_sheets_url"),
        "google_sheets_worksheet": brand.get("google_sheets_worksheet"),
        "date_offset": brand.get("date_offset"),
        "review_expressions_in_instagram": brand.get("review_expressions_in_instagram"),
    }, ensure_ascii=False, indent=2))

    args = Args()
    if _DATE_OVERRIDE:
        args.date = _DATE_OVERRIDE
        print(f"\n[검증] 날짜 직접 지정: {_DATE_OVERRIDE} (운영은 그저께 자동)")
    exprs = _compute_review_expressions_for_brand(args, brand, top_n=5)

    _basis = _DATE_OVERRIDE or f"그저께, date_offset={brand.get('date_offset')}"
    print(f"\n=== 추출된 리뷰 인상표현: {len(exprs)}건 ({_basis}) ===")
    for i, e in enumerate(exprs, 1):
        print(f"  {i}. 💎 {e.get('expression')}")
        if e.get("reason"):
            print(f"       └ {e.get('reason')}")

    insights = {"review_expressions": exprs}
    card = build_instagram_daily_insights_card(
        pd.DataFrame(),
        insights,
        title_override=f"📱 {brand['name']} 인스타그램 일일 인사이트",
    )

    print("\n=== 실제 전송될 카드(JSON, 무발송) ===")
    print(json.dumps(card, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
