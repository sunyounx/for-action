import argparse
import json
import sys
import io
import time
import traceback
from datetime import datetime, timedelta, timezone

import pandas as pd

KST = timezone(timedelta(hours=9))

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from src.data_loader import load_data, filter_by_date, summarize
from src.preprocessor import preprocess
from src.analyzer import run_analysis, extract_review_phrases, daily_unusual_keywords
from src.copy_generator import generate_copies, extract_special_expressions
from src.config import TEAMS_WEBHOOK_URL_NOTIFY
from src.notifier import send_to_teams, send_error_to_teams, send_simple_notify
from src import embedding_store
from src.tfidf_corpus import update_reviews_corpus

from run_instagram_daily import run_instagram_daily_for_date

# region agent log
_DEBUG_LOG = "debug-883035.log"


def _agent_log(hypothesis_id: str, location: str, message: str, data: dict) -> None:
    try:
        with open(_DEBUG_LOG, "a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "sessionId": "883035",
                        "hypothesisId": hypothesis_id,
                        "location": location,
                        "message": message,
                        "data": data,
                        "timestamp": int(time.time() * 1000),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    except Exception:
        pass


# endregion


def parse_args():
    parser = argparse.ArgumentParser(description="키워드 & 카피 인사이트 자동화")
    parser.add_argument(
        "--source", choices=["csv", "sheets"], default="csv",
        help="데이터 소스 (기본: csv)",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="전체 리뷰 분석 (날짜 필터 없음, 기본은 어제)",
    )
    parser.add_argument(
        "--yesterday", action="store_true",
        help="어제 날짜 리뷰만 분석 (기본값)",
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
    parser.add_argument(
        "--init-embeddings", action="store_true",
        help="과거 리뷰 벡터 일괄 생성 (최초 1회 또는 재구축용)",
    )
    parser.add_argument(
        "--force-refresh", action="store_true",
        help="Sheets 캐시 무시하고 API에서 새로 받음",
    )
    return parser.parse_args()


def _bootstrap_embeddings(full_df, today_df=None):
    """과거 리뷰에서 어구를 추출하여 벡터 저장소를 초기화합니다."""
    print("=" * 50)
    print("  임베딩 초기화 (과거 어구 벡터화)")
    print("=" * 50)

    if today_df is not None and len(today_df) > 0:
        today_idx = set(today_df.index)
        hist_df = full_df[~full_df.index.isin(today_idx)]
    else:
        hist_df = full_df

    print(f"  과거 리뷰 {len(hist_df)}건에서 어구 추출 중...")
    phrases = extract_review_phrases(hist_df)
    print(f"  추출된 어구: {len(phrases)}개")

    embedding_store.bootstrap(phrases)


def main():
    args = parse_args()

    print("=" * 60)
    print("  키워드 & 카피 인사이트 자동화")
    print("=" * 60)

    total_start = time.perf_counter()
    try:
        # Instagram 일일 인사이트를 먼저 실행 (단일 실행 파일 목표)
        # - workflow/배치에서 main.py만 호출하도록 하므로 여기서 항상 실행합니다.
        if args.all:
            insta_date_arg = "yesterday"
        elif args.today_only:
            insta_date_arg = "today"
        elif args.date:
            insta_date_arg = args.date
        elif args.yesterday:
            insta_date_arg = "yesterday"
        else:
            insta_date_arg = "yesterday"

        print("\n[ Instagram ] 선행 실행")
        try:
            run_instagram_daily_for_date(insta_date_arg, save_keywords=False)
        except Exception as e:
            # Instagram이 실패해도 리뷰 파이프라인은 계속 진행
            print(f"  [Instagram] 스킵/실패: {str(e).split(chr(10))[0][:160]}")

        # Phase 1: 데이터 로딩
        print("\n[ Phase 1 ] 데이터 로딩")
        print("-" * 40)
        t0 = time.perf_counter()
        full_df = load_data(source=args.source, force_refresh=args.force_refresh)
        summarize(full_df)
        print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

        # Phase 1.5: 날짜 필터링 (기본: 어제)
        today_df = None
        historical_df = None
        if args.all:
            use_date_filter = False
        else:
            use_date_filter = True
            target = args.date if args.date else None
            filter_yesterday = args.yesterday or (not args.today_only and not args.date)
            # --date yesterday | today → 실제 날짜로 변환
            if target == "yesterday":
                target = (datetime.now(KST) - timedelta(days=1)).strftime("%Y-%m-%d")
                filter_yesterday = True
            elif target == "today":
                target = datetime.now(KST).strftime("%Y-%m-%d")
                filter_yesterday = False
            # region agent log
            _agent_log(
                "H1",
                "main.py:before_filter_by_date",
                "date_filter_inputs",
                {
                    "args_date": args.date,
                    "args_yesterday": args.yesterday,
                    "args_today_only": args.today_only,
                    "args_all": args.all,
                    "target_after_kw": target,
                    "filter_yesterday": filter_yesterday,
                    "kst_today": datetime.now(KST).strftime("%Y-%m-%d"),
                    "kst_yesterday": (datetime.now(KST) - timedelta(days=1)).strftime("%Y-%m-%d"),
                    "df_date_min": str(full_df["date"].min()) if "date" in full_df.columns else None,
                    "df_date_max": str(full_df["date"].max()) if "date" in full_df.columns else None,
                    "utc_now_normalize": str(pd.Timestamp.now(tz="UTC").normalize()),
                    "local_now_normalize": str(pd.Timestamp.now().normalize()),
                },
            )
            # endregion
            today_df = filter_by_date(full_df, target, yesterday=filter_yesterday)

        if use_date_filter:
            if len(today_df) == 0:
                print("\n분석할 리뷰가 없습니다. 종료합니다.")
                return
            today_idx = set(today_df.index)
            historical_df = full_df[~full_df.index.isin(today_idx)]
            df = today_df
        else:
            df = full_df
            # IDF 트렌드 키워드용: 날짜 필터 없어도 today/historical 분할 (최근 20% vs 80%)
            if len(full_df) >= 10:
                sort_col = "created_at" if "created_at" in full_df.columns else "date"
                full_sorted = full_df.sort_values(sort_col).reset_index(drop=True)
                # 50건 미만이면 50/50 분할로 today 키워드 다양성 확보 (80/20시 7건만 되면 3개만 나옴)
                ratio = 0.5 if len(full_sorted) < 50 else 0.8
                split = max(int(len(full_sorted) * ratio), 5)
                historical_df = full_sorted.iloc[:split]
                today_df = full_sorted.iloc[split:]

        # Corpus 업데이트: (필터된) 오늘 리뷰를 토큰 문서로 Parquet에 누적
        try:
            corpus_path = update_reviews_corpus(df)
            print(f"  [Corpus] 업데이트: {corpus_path.name}")
        except Exception as e:
            print(f"  [Corpus] 업데이트 실패: {str(e).split(chr(10))[0][:120]}")

        # 임베딩 초기화 (--init-embeddings 또는 최초 실행)
        if args.init_embeddings or (
            not embedding_store.has_vectors()
            and historical_df is not None
        ):
            _bootstrap_embeddings(full_df, today_df)
            if args.init_embeddings:
                print("\n임베딩 초기화 완료.")
                return

        # Phase 2: 전처리
        print("\n[ Phase 2 ] 전처리")
        print("-" * 40)
        t0 = time.perf_counter()
        df = preprocess(df)
        print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

        # Phase 3: NLP 분석
        print()
        t0 = time.perf_counter()
        results = run_analysis(df)
        print(f"\n  ⏱ Phase 3 (NLP): {time.perf_counter() - t0:.1f}초")

        # Phase 3.5a: 일간 특이 키워드 (역사 IDF 대비)
        if historical_df is not None:
            print()
            print("=" * 50)
            print("  Phase 3.5a: 일간 특이 키워드")
            print("=" * 50)
            t0 = time.perf_counter()
            idf_today = today_df if today_df is not None else df
            unusual_kw = daily_unusual_keywords(idf_today, historical_df)
            results["unusual_keywords"] = unusual_kw
            print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

        # --- [신규] 리뷰 전체 기반 (인상적 표현 + BERT 신규 탐지 테스트) ---
        today_reviews = df["content"].dropna().unique().tolist()

        # --- [기존] 어구 단위 기반 (주석 처리, 복원 시 아래 주석 해제) ---
        # today_phrases = extract_review_phrases(df)
        # phrases_for_llm = list(today_phrases)
        # if "smart_phrases" in results and isinstance(results["smart_phrases"], pd.DataFrame):
        #     extra = results["smart_phrases"]["phrase"].dropna().tolist()
        #     phrases_for_llm = list(set(phrases_for_llm) | set(extra))
        # if "smart_sentiment_phrases" in results and results["smart_sentiment_phrases"]:
        #     for sent_data in results["smart_sentiment_phrases"].values():
        #         if isinstance(sent_data, dict):
        #             for theme_items in sent_data.values():
        #                 for item in theme_items:
        #                     p = item.get("phrase") if isinstance(item, dict) else item
        #                     if p:
        #                         phrases_for_llm.append(p)
        #     phrases_for_llm = list(set(phrases_for_llm))

        # Phase 3.5b: 벡터 기반 신규 표현 탐지 (리뷰 전체)
        novel_expressions = []
        if embedding_store.has_vectors():
            print()
            print("=" * 50)
            print("  Phase 3.5b: 의미적 신규 표현 탐지 (리뷰 전체)")
            print("=" * 50)
            print(f"  오늘 리뷰 {len(today_reviews)}건 벡터 비교 중...")
            t0 = time.perf_counter()
            novel_expressions = embedding_store.find_novel(today_reviews)
            print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

            if novel_expressions:
                print(f"\n  의미적 신규 표현 ({len(novel_expressions)}건)")
                for item in novel_expressions:
                    print(f"    🆕 {item['phrase']}  (유사도: {item['max_similarity']:.3f})")
            else:
                print("  의미적 신규 표현이 없습니다.")

        results["novel_expressions"] = novel_expressions

        # Phase 4: AI 표현 추출 + 카피 생성
        copies = {}
        if not args.no_copy:
            print()
            print("=" * 50)
            print("  Phase 3.5c: AI가 뽑은 인상적인 표현 (리뷰 전체)")
            print("=" * 50)
            t0 = time.perf_counter()
            # [신규] 리뷰 전체에서 인상적 표현 추출
            llm_expressions = extract_special_expressions(reviews=today_reviews)
            # [기존] 어구 단위: llm_expressions = extract_special_expressions(phrases=phrases_for_llm)
            print(f"  ⏱ {time.perf_counter() - t0:.1f}초")
            results["llm_expressions"] = llm_expressions
            for item in llm_expressions:
                print(f"    {item['expression']}")
                if item["reason"]:
                    print(f"       -> {item['reason']}")

            print()
            t0 = time.perf_counter()
            copies = generate_copies(results)
            print(f"\n  ⏱ Phase 4 (AI 카피): {time.perf_counter() - t0:.1f}초")

        # Phase 5: Teams 알림
        print()
        t0 = time.perf_counter()
        sent = send_to_teams(results, copies)
        print(f"  ⏱ Phase 5 (Teams): {time.perf_counter() - t0:.1f}초")
        if sent:
            if not (TEAMS_WEBHOOK_URL_NOTIFY or "").strip():
                print("  [NOTIFY] TEAMS_WEBHOOK_URL_NOTIFY 미설정 - 건너뜀")
            else:
                try:
                    ok = send_simple_notify("오늘의 키워드 & 카피 인사이트가 도착했습니다!")
                    print("  [NOTIFY] 전송 완료" if ok else "  [NOTIFY] 전송 실패 (URL 또는 HTTP 확인)")
                except Exception as e:
                    print(f"  [NOTIFY] 오류: {e}")

        # 신규 표현 TOP 10만 저장 (11+는 내일 재등장 가능)
        if novel_expressions:
            shown_phrases = [item["phrase"] for item in novel_expressions]
            embedding_store.save_shown(shown_phrases)
            embedding_store.mark_shown_in_vectors(shown_phrases)
            print(f"\n  [EmbeddingStore] {len(shown_phrases)}개 신규 표현 저장 완료")

        print(f"\n처리 완료. (총 {time.perf_counter() - total_start:.1f}초)")

    except Exception as e:
        print(f"\n[오류] 파이프라인 실행 중 예외 발생:\n{traceback.format_exc()}")
        send_error_to_teams(str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
