"""인스타그램 감시: 신규 게시물 감지 후 Teams 전송. 9~18시에 5분마다 실행."""
import time
from datetime import datetime
from pathlib import Path

from src.instagram_client import fetch_and_detect_new, fetch_all_targets, save_instagram_cache
from src.notifier import send_instagram_new_posts

DATA_DIR = Path(__file__).resolve().parent / "data"
CATCHUP_MARKER = DATA_DIR / "insta_morning_catchup_done.txt"


def run_once():
    """1회 모니터링 실행 (신규만)."""
    full_df, new_posts = fetch_and_detect_new()
    if new_posts.empty:
        print("  신규 게시물 없음")
        return
    print(f"  신규 {len(new_posts)}건 감지")
    for _, row in new_posts.iterrows():
        print(f"    - @{row['account']}: {str(row.get('caption', ''))[:50]}...")
    if send_instagram_new_posts(new_posts):
        print("  Teams 전송 완료")
    else:
        print("  Teams 전송 실패 (TEAMS_WEBHOOK_URL 확인)")


def run_morning_catchup():
    """9시 집계: 야간 미수집분 전체 긁어서 Teams 전송 (하루 1회)."""
    today = datetime.now().strftime("%Y-%m-%d")
    DATA_DIR.mkdir(exist_ok=True)
    if CATCHUP_MARKER.exists() and CATCHUP_MARKER.read_text(encoding="utf-8").strip() == today:
        print("  금일 9시 집계 이미 완료")
        return
    print("  [9시 집계] 전체 수집 중...")
    df = fetch_all_targets()
    if df.empty:
        print("  수집된 데이터 없음")
        return
    save_instagram_cache(df)
    main = df[df["is_carousel_child"] == False] if "is_carousel_child" in df.columns else df
    if main.empty:
        print("  메인 게시물 없음")
        return
    print(f"  총 {len(main)}건 Teams 전송")
    if send_instagram_new_posts(main, title_override="금일 9시 인스타그램 집계"):
        CATCHUP_MARKER.write_text(today, encoding="utf-8")
        print("  9시 집계 Teams 전송 완료")
    else:
        print("  Teams 전송 실패")


def main():
    print("=" * 50)
    print("  Instagram 감시 (9~18시, 5분마다)")
    print("=" * 50)
    while True:
        now = datetime.now()
        if 9 <= now.hour < 18:
            try:
                print(f"\n[{now.strftime('%Y-%m-%d %H:%M')}] 모니터링 중...")
                if now.hour == 9 and now.minute < 10:
                    run_morning_catchup()
                else:
                    run_once()
            except Exception as e:
                print(f"  [오류] {e}")
        else:
            print(f"[{now.strftime('%H:%M')}] 업무시간 외 (9~18시만 실행)")
        time.sleep(300)  # 5분


if __name__ == "__main__":
    main()
