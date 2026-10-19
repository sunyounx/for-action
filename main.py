import argparse
import json
import sys
import io
import time
import traceback
from datetime import datetime, timedelta, timezone

import pandas as pd

KST = timezone(timedelta(hours=9))

if not isinstance(sys.stdout, io.TextIOWrapper) or sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True)

from src.data_loader import load_data, filter_by_date, summarize
from src.preprocessor import preprocess
from src.analyzer import run_analysis, extract_review_phrases, daily_unusual_keywords
from src.copy_generator import generate_copies, extract_special_expressions
from src.config import (
    GOOGLE_SHEETS_WORKSHEET,
    LABS_DEEP_LINK,
    PIPELINE_BRANDS,
    TEAMS_WEBHOOK_URL,
    TEAMS_WEBHOOK_URL_NOTIFY,
)
from src.notifier import send_expressions_to_chat, send_to_teams, send_error_to_teams, send_simple_notify, TeamsQueueError
from src import embedding_store
from src.tfidf_corpus import reviews_tfidf_corpus_path, update_reviews_corpus
from src import db

from run_instagram_daily import run_instagram_daily_for_date, send_review_only_card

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
    parser.add_argument(
        "--no-chat", action="store_true",
        help="채팅방(서브 웹훅) 알림을 보내지 않음 (채널만 전송)",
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


def _unique_hooks(*urls) -> list[str]:
    """빈 값과 중복을 뺀 웹훅 목록(순서 유지)."""
    out = []
    for u in urls:
        u = (u or "").strip()
        if u and u not in out:
            out.append(u)
    return out


def _brand_chat_hook(args, brand: dict | None) -> str:
    """브랜드 채팅방 웹훅. 채널방에 보내는 모든 카드를 여기에도 보낸다. --no-chat이면 빈 값.

    chat_webhook_url이 없으면 기존 표현 카드 방(expressions_webhook_url)을 채팅방으로 쓴다.
    """
    if not brand or getattr(args, "no_chat", False):
        return ""
    return (brand.get("chat_webhook_url") or brand.get("expressions_webhook_url") or "").strip()


def _brand_deep_link(brand: dict | None) -> str | None:
    """브랜드 JSON의 deep_link 우선, 없으면 전역 LABS_DEEP_LINK."""
    if brand:
        s = (brand.get("deep_link") or "").strip()
        if s:
            return s
    return (LABS_DEEP_LINK or "").strip() or None


def _instagram_targets_for_brand(brand: dict | None):
    """None: .env INSTAGRAM_TARGETS 사용. dict이 targets 비어 있으면 인스타 스킵([])."""
    if brand is None:
        return None
    s = (brand.get("instagram_targets") or "").strip()
    if not s:
        return []
    return [t.strip() for t in s.split(",") if t.strip()]


def _compute_review_expressions_for_brand(args, brand: dict, top_n: int = 5) -> list:
    """플래그 브랜드 전용: 시트에서 기준일(date_offset) 리뷰의 인상적 표현만 추출.

    인스타 카드에 통합할 용도. 전체 리뷰 파이프라인(키워드/카피/임베딩)은 수행하지 않는다.
    """
    url = (brand.get("google_sheets_url") or "").strip()
    if not url:
        return []
    brand_id = brand["id"]
    load_kw: dict = {"source": args.source, "force_refresh": args.force_refresh}
    ws = (brand.get("google_sheets_worksheet") or "").strip() or GOOGLE_SHEETS_WORKSHEET
    load_kw["cache_key"] = brand_id
    load_kw["url"] = url
    load_kw["worksheet_name"] = ws
    sheets_auth = (brand.get("sheets_auth") or "").strip().lower()
    if sheets_auth in ("oauth", "service_account"):
        load_kw["auth_method"] = sheets_auth

    full_df = load_data(**load_kw)

    if args.all:
        df = full_df
    else:
        date_offset = int(brand.get("date_offset", 1)) or 1
        if date_offset < 1:
            date_offset = 1
        if args.date:
            target, filter_yesterday = args.date, False
        elif args.yesterday:
            target = (datetime.now(KST) - timedelta(days=1)).strftime("%Y-%m-%d")
            filter_yesterday = True
        elif args.today_only:
            target = datetime.now(KST).strftime("%Y-%m-%d")
            filter_yesterday = False
        else:
            target = (datetime.now(KST) - timedelta(days=date_offset)).strftime("%Y-%m-%d")
            filter_yesterday = False
        df = filter_by_date(full_df, target, yesterday=filter_yesterday)

    if df is None or len(df) == 0:
        return []
    df = preprocess(df)
    if df is None or len(df) == 0:
        return []
    stories = df["content"].dropna().unique().tolist()
    if not stories:
        return []
    return extract_special_expressions(reviews=stories, brand_id=brand_id, top_n=top_n) or []


def _run_brand_iteration(args, insta_date_arg, brand: dict | None) -> bool:
    """브랜드별: 인스타 → 리뷰 파이프라인 → Teams. Returns True if main() should exit early (--init-embeddings)."""
    blabel = (brand.get("name") if brand else "") or "기본"

    # 플래그 브랜드: 리뷰 인상표현을 인스타 카드에 '통합' (별도 리뷰 리포트 미발송)
    merge_review_exprs = bool(
        brand
        and brand.get("review_expressions_in_instagram")
        and (brand.get("google_sheets_url") or "").strip()
    )
    review_expressions: list = []
    if merge_review_exprs:
        print(f"\n[ 리뷰표현 · {blabel} ] 인스타 카드 통합용 추출")
        try:
            review_expressions = _compute_review_expressions_for_brand(args, brand, top_n=5)
            print(f"  [리뷰표현] {len(review_expressions)}건 추출")
        except Exception as e:
            print(f"  [리뷰표현] 추출 실패(건너뜀): {str(e).split(chr(10))[0][:160]}")
            review_expressions = []

    print(f"\n[ Instagram · {blabel} ] 선행 실행")
    ig_sent = False
    try:
        ig = _instagram_targets_for_brand(brand)
        ig_sent = run_instagram_daily_for_date(
            insta_date_arg,
            save_keywords=False,
            instagram_targets=ig,
            teams_webhook_url=(brand.get("teams_webhook_url") or "").strip() or None if brand else None,
            title_override=(f"📱 {brand['name']} 인스타그램 일일 인사이트" if brand else None),
            deep_link=_brand_deep_link(brand),
            brand_id=(brand["id"] if brand else None),
            review_expressions=review_expressions if merge_review_exprs else None,
            chat_webhook_url=_brand_chat_hook(args, brand) or None,
        )
    except TeamsQueueError:
        # defer 큐 적재 실패는 치명적 → swallow하지 않고 브랜드 루프의 버그방 에러 알림으로 승격
        raise
    except Exception as e:
        print(f"  [Instagram] 스킵/실패: {str(e).split(chr(10))[0][:160]}")
        # 인스타 단계가 예외로 아무것도 전송하지 못함(예: 토큰 무효화/fetch 실패).
        # 통합 모드이고 리뷰 인상표현이 있으면 리뷰 단독이라도 전송 (둘 중 하나만 성공해도 알림).
        if merge_review_exprs and review_expressions and not ig_sent:
            print(f"  [{blabel}] 인스타 실패 → 리뷰 인상표현만 단독 전송 시도")
            try:
                ig_sent = send_review_only_card(
                    review_expressions,
                    (brand.get("teams_webhook_url") or "").strip() or None,
                    f"📱 {brand['name']} 인스타그램 일일 인사이트",
                    _brand_deep_link(brand),
                    chat_webhook_url=_brand_chat_hook(args, brand) or None,
                )
            except Exception as e2:
                print(f"  [리뷰 단독] 전송 실패: {str(e2).split(chr(10))[0][:160]}")

    # 플래그 브랜드: 인스타 카드에 리뷰 인상표현을 통합 발송했으므로 전체 리뷰 리포트는 생략.
    if merge_review_exprs:
        print(f"  [{blabel}] 리뷰 인상표현을 인스타 카드에 통합 → 별도 리뷰 리포트 건너뜀")
        return False

    # 시트 URL이 없는 브랜드 = '인스타 단독'. 알럿(notify) 전송 후 리뷰 파이프라인은 건너뜀.
    if brand and not (brand.get("google_sheets_url") or "").strip():
        notify_wh = (brand.get("teams_webhook_url_notify") or "").strip()
        no_chat = getattr(args, "no_chat", False)
        if ig_sent and notify_wh and not no_chat:
            try:
                ok = send_simple_notify(
                    f"[{blabel}] 인스타그램 일일 인사이트가 도착했습니다!",
                    webhook_url=notify_wh,
                    deep_link=_brand_deep_link(brand),
                )
                print("  [NOTIFY] 전송 완료" if ok else "  [NOTIFY] 전송 실패 (URL 또는 HTTP 확인)")
            except Exception as e:
                print(f"  [NOTIFY] 오류: {e}")
        elif not notify_wh:
            print(f"  [{blabel}] 알럿(notify) 웹훅 미설정 - 알럿 건너뜀")
        print(f"  [{blabel}] 인스타 단독 브랜드 → 리뷰 단계 건너뜀")
        return False

    brand_id = brand["id"] if brand else None
    brand_label = brand.get("name") if brand else None
    teams_link = (brand.get("teams_webhook_url") or "").strip() if brand else ""
    notify_link = (brand.get("teams_webhook_url_notify") or "").strip() if brand else ""
    deep_link = _brand_deep_link(brand)
    r_corpus_path = reviews_tfidf_corpus_path(brand_id) if brand_id else None

    load_kw: dict = {"source": args.source, "force_refresh": args.force_refresh}
    if brand:
        ws = (brand.get("google_sheets_worksheet") or "").strip() or GOOGLE_SHEETS_WORKSHEET
        load_kw["cache_key"] = brand_id
        load_kw["url"] = brand["google_sheets_url"]
        load_kw["worksheet_name"] = ws
        sheets_auth = (brand.get("sheets_auth") or "").strip().lower()
        if sheets_auth == "oauth":
            load_kw["auth_method"] = "oauth"
        elif sheets_auth == "service_account":
            load_kw["auth_method"] = "service_account"

    print(f"\n[ Phase 1 · {blabel} ] 데이터 로딩")
    print("-" * 40)
    t0 = time.perf_counter()
    full_df = load_data(**load_kw)
    summarize(full_df)
    print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

    today_df = None
    historical_df = None
    if args.all:
        use_date_filter = False
    else:
        use_date_filter = True
        date_offset = int(brand.get("date_offset", 1)) if brand else 1
        if date_offset < 1:
            date_offset = 1
        if not args.date and not args.yesterday and not args.today_only:
            target = (datetime.now(KST) - timedelta(days=date_offset)).strftime("%Y-%m-%d")
            filter_yesterday = False
        else:
            if args.date:
                target = args.date
            elif args.yesterday:
                target = (datetime.now(KST) - timedelta(days=1)).strftime("%Y-%m-%d")
            elif args.today_only:
                target = datetime.now(KST).strftime("%Y-%m-%d")
            else:
                target = None
            filter_yesterday = args.yesterday or (not args.today_only and not args.date)
        if target == "yesterday":
            target = (datetime.now(KST) - timedelta(days=1)).strftime("%Y-%m-%d")
            filter_yesterday = True
        elif target == "today":
            target = datetime.now(KST).strftime("%Y-%m-%d")
            filter_yesterday = False
        _agent_log(
            "H1",
            "main.py:before_filter_by_date",
            "date_filter_inputs",
            {
                "brand_id": brand_id,
                "args_date": args.date,
                "args_yesterday": args.yesterday,
                "args_today_only": args.today_only,
                "args_all": args.all,
                "date_offset": date_offset if not args.all else None,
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
        today_df = filter_by_date(full_df, target, yesterday=filter_yesterday)

    if use_date_filter:
        if len(today_df) == 0:
            print(f"\n[{blabel}] 분석할 리뷰가 없습니다. 이 브랜드는 건너뜁니다.")
            return False
        today_idx = set(today_df.index)
        historical_df = full_df[~full_df.index.isin(today_idx)]
        df = today_df
    else:
        df = full_df
        if len(full_df) >= 10:
            sort_col = "created_at" if "created_at" in full_df.columns else "date"
            full_sorted = full_df.sort_values(sort_col).reset_index(drop=True)
            ratio = 0.5 if len(full_sorted) < 50 else 0.8
            split = max(int(len(full_sorted) * ratio), 5)
            historical_df = full_sorted.iloc[:split]
            today_df = full_sorted.iloc[split:]

    try:
        corpus_path = update_reviews_corpus(full_df, brand_id=brand_id)
        print(f"  [Corpus] 업데이트: {corpus_path.name} ({len(full_df)}건)")
    except Exception as e:
        print(f"  [Corpus] 업데이트 실패: {str(e).split(chr(10))[0][:120]}")

    if args.init_embeddings:
        _bootstrap_embeddings(full_df, today_df)
        print("\n임베딩 초기화 완료.")
        return True

    if not embedding_store.has_vectors():
        print("  [경고] phrase_vectors가 비어 있습니다. 신규 표현 탐지를 건너뜁니다.")
        print("  [경고] 초기화하려면: python main.py --init-embeddings --source sheets")

    print(f"\n[ Phase 2 · {blabel} ] 전처리")
    print("-" * 40)
    t0 = time.perf_counter()
    df = preprocess(df)
    print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

    if df is None or len(df) == 0:
        print(f"\n[{blabel}] 전처리 후 분석할 리뷰가 없습니다 (모두 최소 글자수 미만). 이 브랜드는 건너뜁니다.")
        return False

    print()
    t0 = time.perf_counter()
    results = run_analysis(df, corpus_brand_id=brand_id)
    print(f"\n  ⏱ Phase 3 (NLP): {time.perf_counter() - t0:.1f}초")

    if historical_df is not None:
        print()
        print("=" * 50)
        print("  Phase 3.5a: 일간 특이 키워드")
        print("=" * 50)
        t0 = time.perf_counter()
        idf_today = today_df if today_df is not None else df
        unusual_kw = daily_unusual_keywords(
            idf_today, historical_df, brand_id=brand_id
        )
        results["unusual_keywords"] = unusual_kw
        print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

    today_stories = df["content"].dropna().unique().tolist()

    novel_expressions = []
    if embedding_store.has_vectors():
        print()
        print("=" * 50)
        print("  Phase 3.5b: 의미적 신규 표현 탐지 (리뷰 전체)")
        print("=" * 50)
        print(f"  오늘 리뷰 {len(today_stories)}건 벡터 비교 중...")
        t0 = time.perf_counter()
        novel_expressions = embedding_store.find_novel(today_stories)
        print(f"  ⏱ {time.perf_counter() - t0:.1f}초")

        if novel_expressions:
            print(f"\n  의미적 신규 표현 ({len(novel_expressions)}건)")
            for item in novel_expressions:
                print(f"    🆕 {item['phrase']}  (유사도: {item['max_similarity']:.3f})")
        else:
            print("  의미적 신규 표현이 없습니다.")

    results["novel_expressions"] = novel_expressions

    copies = {}
    if not args.no_copy:
        print()
        print("=" * 50)
        print("  Phase 3.5c: AI가 뽑은 인상적인 표현 (리뷰 전체)")
        print("=" * 50)
        t0 = time.perf_counter()
        llm_expressions = extract_special_expressions(reviews=today_stories, brand_id=brand_id)
        print(f"  ⏱ {time.perf_counter() - t0:.1f}초")
        results["llm_expressions"] = llm_expressions
        for item in llm_expressions:
            print(f"    {item['expression']}")
            if item["reason"]:
                print(f"       -> {item['reason']}")

        print()
        t0 = time.perf_counter()
        copies = generate_copies(results, brand_id=brand_id)
        print(f"\n  ⏱ Phase 4 (AI 카피): {time.perf_counter() - t0:.1f}초")

    print()
    t0 = time.perf_counter()
    # 리뷰 리포트: 채널방(teams_webhook_url) + 채팅방(chat_webhook_url) 모두
    report_hooks = _unique_hooks(teams_link, _brand_chat_hook(args, brand)) or [None]
    sent = False
    for hook in report_hooks:
        ok = send_to_teams(
            results,
            copies,
            webhook_url=hook,
            brand_label=brand_label,
        )
        sent = sent or bool(ok)
    print(f"  ⏱ Phase 5 (Teams): {time.perf_counter() - t0:.1f}초")

    if use_date_filter:
        sheet_date_str = target
    else:
        try:
            if "date" in df.columns and len(df) > 0:
                sheet_date_str = (
                    pd.to_datetime(df["date"], errors="coerce").dropna().max().strftime("%Y-%m-%d")
                )
            else:
                sheet_date_str = datetime.now(KST).strftime("%Y-%m-%d")
        except Exception:
            sheet_date_str = datetime.now(KST).strftime("%Y-%m-%d")

    print(f"  [Sheets] date_str={sheet_date_str!r}, brand_id={brand_id!r}")
    try:
        from src.sheets_writer import append_daily_results

        sheets_auth = None
        if brand:
            sa = (brand.get("sheets_auth") or "").strip().lower()
            if sa in ("oauth", "service_account"):
                sheets_auth = sa
        if append_daily_results(
            brand_id=brand_id,
            results=results,
            date_str=sheet_date_str,
            auth_method=sheets_auth,
        ):
            print("  [Sheets] 적재 완료")
    except Exception as e:
        print(f"  [Sheets] 적재 실패: {e}")

    no_chat = getattr(args, "no_chat", False)
    notify_wh = (notify_link or TEAMS_WEBHOOK_URL_NOTIFY or "").strip()
    split_expr = bool(brand.get("expressions_to_chat")) if brand else False
    # 인상적 표현 카드 전용 웹훅(브랜드별). 지정 시 notify 방 대신 이 방(예: 크리에이티브)으로만 발송.
    expr_wh = (brand.get("expressions_webhook_url") or "").strip() if brand else ""
    expr_dedicated = bool(expr_wh)
    expr_wh = expr_wh or notify_wh
    # 딥링크(도착 알림) 카드 발송 중단 플래그(브랜드별).
    disable_notify_card = bool(brand.get("disable_notify_card")) if brand else False
    if no_chat:
        print("  [CHAT] --no-chat 플래그 → 채팅방 전송 건너뜀")
    else:
        if split_expr and expr_wh:
            # chat_webhook_url이 있으면 표현 카드도 채널방·채팅방(+전용 방)에 모두 보낸다.
            chat_hook = _brand_chat_hook(args, brand)
            expr_hooks = _unique_hooks(teams_link, chat_hook, expr_wh) if chat_hook else [expr_wh]
            for hook in expr_hooks:
                send_expressions_to_chat(
                    results,
                    webhook_url=hook,
                    brand_label=brand_label,
                    deep_link=None if expr_dedicated else deep_link,
                )
        if disable_notify_card:
            print(f"  [{blabel}] disable_notify_card=true → 딥링크 알림 카드 건너뜀")
        elif sent:
            if not notify_wh:
                print("  [NOTIFY] TEAMS_WEBHOOK_URL_NOTIFY(또는 브랜드별) 미설정 - 건너뜀")
            else:
                try:
                    ok = send_simple_notify(
                        f"[{blabel}] 오늘의 키워드 & 카피 인사이트가 도착했습니다!",
                        webhook_url=notify_wh or None,
                        deep_link=deep_link,
                    )
                    print("  [NOTIFY] 전송 완료" if ok else "  [NOTIFY] 전송 실패 (URL 또는 HTTP 확인)")
                except Exception as e:
                    print(f"  [NOTIFY] 오류: {e}")

    if novel_expressions:
        shown_phrases = [item["phrase"] for item in novel_expressions]
        embedding_store.save_shown(shown_phrases)
        embedding_store.mark_shown_in_vectors(shown_phrases)
        print(f"\n  [EmbeddingStore] {len(shown_phrases)}개 신규 표현 저장 완료")

    return False


def main():
    args = parse_args()

    db.init_tables()

    print("=" * 60)
    print("  키워드 & 카피 인사이트 자동화")
    print("=" * 60)

    total_start = time.perf_counter()
    try:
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

        if PIPELINE_BRANDS and args.source == "sheets":
            brands_to_run = list(PIPELINE_BRANDS)
        else:
            if PIPELINE_BRANDS and args.source != "sheets":
                print(
                    "[경고] PIPELINE_BRANDS_JSON은 --source sheets와 함께만 멀티 브랜드로 실행됩니다. 단일 모드로 진행합니다."
                )
            brands_to_run = [None]

        for brand in brands_to_run:
            if brand:
                print("\n" + "#" * 60)
                print(f"### {brand['name']} ({brand['id']}) ###")
                print("#" * 60)
            try:
                if _run_brand_iteration(args, insta_date_arg, brand):
                    return
            except Exception as e:
                print(f"\n[오류] 브랜드 실행 중 예외 발생:\n{traceback.format_exc()}")
                bl = (brand.get("name") if brand else None) or None
                err_wh = ((brand.get("teams_webhook_url") or "").strip() if brand else "") or None
                send_error_to_teams(
                    str(e),
                    webhook_url=err_wh,
                    deep_link=_brand_deep_link(brand),
                    brand_label=bl,
                )

        print(f"\n처리 완료. (총 {time.perf_counter() - total_start:.1f}초)")

    except Exception as e:
        print(f"\n[오류] 파이프라인 실행 중 예외 발생:\n{traceback.format_exc()}")
        send_error_to_teams(
            str(e),
            webhook_url=(TEAMS_WEBHOOK_URL or "").strip() or None,
            deep_link=_brand_deep_link(None),
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
