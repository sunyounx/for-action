"""Instagram 일일 인사이트: 당일 게시물 수집 → 전부 인사이트 추출 → Gemini가 마케팅 가치 높은 순으로 베스트 N 선정 → Teams 전송."""
import argparse
import sys
from datetime import date, datetime, timedelta, timezone

from src.config import INSTAGRAM_ACCESS_TOKEN, INSTAGRAM_USER_ID, INSTAGRAM_TARGETS
from src.instagram_client import fetch_posts_by_date
from src.instagram_insights import extract_insights_for_posts, pick_top_for_teams
from src.notifier import send_instagram_daily_insights

KST = timezone(timedelta(hours=9))


def parse_args():
    parser = argparse.ArgumentParser(description="Instagram 일일 인사이트")
    parser.add_argument(
        "--date",
        default="yesterday",
        help="yesterday | today | 또는 ISO 날짜 (예: 2026-03-01)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    if not INSTAGRAM_ACCESS_TOKEN or not INSTAGRAM_USER_ID or not INSTAGRAM_TARGETS:
        print("INSTAGRAM_ACCESS_TOKEN, INSTAGRAM_USER_ID, INSTAGRAM_TARGETS가 .env에 설정되어야 합니다.")
        sys.exit(1)

    now = datetime.now(KST)
    if args.date == "yesterday":
        target_date = (now - timedelta(days=1)).date()
    elif args.date == "today":
        target_date = now.date()
    else:
        try:
            target_date = date.fromisoformat(args.date)
        except ValueError:
            print(f"잘못된 날짜 형식: {args.date} (예: 2026-03-01)")
            sys.exit(1)

    print("=" * 50)
    print(f"  Instagram 일일 인사이트 ({target_date})")
    print("=" * 50)
    print(f"  대상: {INSTAGRAM_TARGETS}")
    print()

    merged, daily_df = fetch_posts_by_date(target_date)
    if daily_df.empty:
        print("  당일 게시물 없음. 종료.")
        return

    print(f"\n  {target_date} 올라온 게시물 {len(daily_df)}건")
    print("  인사이트 추출 중...")
    insights = extract_insights_for_posts(daily_df)
    has_keywords = insights.get("keywords") is not None and not insights.get("keywords").empty
    has_notable = insights.get("notable") is not None and not insights.get("notable").empty
    print(f"  인사이트 추출 완료 (키워드: {has_keywords}, 주목영상: {has_notable})")

    selected = pick_top_for_teams(daily_df, insights)
    if not has_keywords and selected.empty:
        print("  Teams 전송할 내용 없음.")
        return

    if send_instagram_daily_insights(selected, insights):
        print("  Teams 전송 완료")
    else:
        print("  Teams 전송 실패 (TEAMS_WEBHOOK_URL 확인)")


if __name__ == "__main__":
    main()
