"""Instagram 일일 인사이트: 당일 게시물 수집 → 전부 인사이트 추출 → Gemini가 마케팅 가치 높은 순으로 베스트 N 선정 → Teams 전송."""
import argparse
import sys
import time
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
    parser.add_argument(
        "--save-keywords",
        action="store_true",
        help="추출한 전체 키워드를 CSV로 저장 (data/instagram_keywords_YYYY-MM-DD.csv)",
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

    t0 = time.perf_counter()
    merged, daily_df = fetch_posts_by_date(target_date)
    t_fetch = time.perf_counter() - t0
    print(f"  [소요] fetch_posts_by_date: {t_fetch:.1f}초")

    if daily_df.empty:
        print("  당일 게시물 없음. 종료.")
        return

    print(f"\n  {target_date} 올라온 게시물 {len(daily_df)}건")
    print("  인사이트 추출 중...")
    t0 = time.perf_counter()
    keyword_top_n = None if args.save_keywords else 20  # None = 전체 키워드
    insights = extract_insights_for_posts(daily_df, keyword_top_n=keyword_top_n)
    t_insights = time.perf_counter() - t0
    has_keywords = insights.get("keywords") is not None and not insights.get("keywords").empty
    has_notable = insights.get("notable") is not None and not insights.get("notable").empty
    print(f"  인사이트 추출 완료 (키워드: {has_keywords}, 주목영상: {has_notable})")
    print(f"  [소요] extract_insights_for_posts: {t_insights:.1f}초")

    if args.save_keywords and insights.get("keywords") is not None and not insights["keywords"].empty:
        from pathlib import Path
        kw_path = Path(__file__).parent / "data" / f"instagram_keywords_{target_date}.csv"
        kw_path.parent.mkdir(exist_ok=True)
        insights["keywords"].to_csv(kw_path, index=False, encoding="utf-8-sig")
        print(f"  전체 키워드 저장: {kw_path} ({len(insights['keywords'])}개)")

    t0 = time.perf_counter()
    selected = pick_top_for_teams(daily_df, insights)
    t_pick = time.perf_counter() - t0
    print(f"  [소요] pick_top_for_teams: {t_pick:.1f}초")

    if not has_keywords and selected.empty:
        print("  Teams 전송할 내용 없음.")
        return

    t0 = time.perf_counter()
    ok = send_instagram_daily_insights(selected, insights)
    t_send = time.perf_counter() - t0
    print(f"  [소요] send_instagram_daily_insights: {t_send:.1f}초")

    if ok:
        print("  Teams 전송 완료")
    else:
        print("  Teams 전송 실패 (TEAMS_WEBHOOK_URL 확인)")

    total = t_fetch + t_insights + t_pick + t_send
    summary = (
        f"[총 소요] {total:.1f}초\n"
        f"  fetch_posts_by_date: {t_fetch:.1f}초\n"
        f"  extract_insights_for_posts: {t_insights:.1f}초\n"
        f"  pick_top_for_teams: {t_pick:.1f}초\n"
        f"  send_instagram_daily_insights: {t_send:.1f}초"
    )
    print(f"\n  {summary.replace(chr(10), chr(10) + '  ')}")
    # 벤치마크 기록
    from pathlib import Path
    bench_path = Path(__file__).parent / "data" / "instagram_benchmark.txt"
    bench_path.parent.mkdir(exist_ok=True)
    with open(bench_path, "a", encoding="utf-8") as f:
        f.write(f"\n--- {datetime.now(KST).strftime('%Y-%m-%d %H:%M')} ({target_date}, {len(daily_df)}건) ---\n")
        f.write(summary + "\n")


if __name__ == "__main__":
    main()
