import argparse
import sys
import io
import traceback

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from src.data_loader import load_data, filter_by_date, summarize
from src.preprocessor import preprocess
from src.analyzer import run_analysis
from src.copy_generator import generate_copies
from src.notifier import send_to_teams, send_error_to_teams


def parse_args():
    parser = argparse.ArgumentParser(description="키워드 & 카피 인사이트 자동화")
    parser.add_argument(
        "--source", choices=["csv", "sheets"], default="csv",
        help="데이터 소스 (기본: csv)",
    )
    parser.add_argument(
        "--today-only", action="store_true",
        help="오늘 날짜 리뷰만 분석",
    )
    parser.add_argument(
        "--date",
        help="특정 날짜 리뷰만 분석 (예: 2026-03-14)",
    )
    parser.add_argument(
        "--no-copy", action="store_true",
        help="AI 카피 생성 단계를 건너뜀",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    print("=" * 60)
    print("  키워드 & 카피 인사이트 자동화")
    print("=" * 60)

    try:
        # Phase 1: 데이터 로딩
        print("\n[ Phase 1 ] 데이터 로딩")
        print("-" * 40)
        df = load_data(source=args.source)
        summarize(df)

        # Phase 1.5: 날짜 필터링
        if args.today_only or args.date:
            target = args.date if args.date else None
            df = filter_by_date(df, target)
            if len(df) == 0:
                print("\n분석할 리뷰가 없습니다. 종료합니다.")
                return

        # Phase 2: 전처리
        print("\n[ Phase 2 ] 전처리")
        print("-" * 40)
        df = preprocess(df)

        # Phase 3: NLP 분석
        print()
        results = run_analysis(df)

        # Phase 4: AI 카피 생성
        copies = {}
        if not args.no_copy:
            print()
            copies = generate_copies(results)

        # Phase 5: Teams 알림
        print()
        send_to_teams(results, copies)

        print("\n처리 완료.")

    except Exception as e:
        print(f"\n[오류] 파이프라인 실행 중 예외 발생:\n{traceback.format_exc()}")
        send_error_to_teams(str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
