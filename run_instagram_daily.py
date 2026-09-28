"""Instagram 일일 인사이트: 당일 게시물 수집 → 전부 인사이트 추출 → Gemini가 마케팅 가치 높은 순으로 베스트 N 선정 → Teams 전송."""
import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from src.config import BASE_DIR, get_instagram_token, INSTAGRAM_USER_ID, INSTAGRAM_TARGETS, TEAMS_WEBHOOK_URL
from src.instagram_client import fetch_posts_by_date, INSTA_MEDIA_DIR
from src.instagram_insights import extract_insights_for_posts, pick_top_for_teams
from src.notifier import send_instagram_daily_insights

KST = timezone(timedelta(hours=9))


def _cleanup_insta_media(targets: list[str] | None = None):
    """인사이트 추출·전송 완료 후 다운로드한 미디어 파일을 삭제하여 디스크 공간을 확보합니다."""
    if not INSTA_MEDIA_DIR.exists():
        return
    try:
        removed = 0
        freed_bytes = 0
        dirs_to_clean = []
        if targets:
            for account in targets:
                d = INSTA_MEDIA_DIR / account
                if d.resolve().parent != INSTA_MEDIA_DIR.resolve():
                    continue
                if d.is_dir():
                    dirs_to_clean.append(d)
        else:
            dirs_to_clean = [d for d in INSTA_MEDIA_DIR.iterdir() if d.is_dir()]

        for account_dir in dirs_to_clean:
            for f in account_dir.iterdir():
                try:
                    if f.is_file():
                        freed_bytes += f.stat().st_size
                        f.unlink(missing_ok=True)
                        removed += 1
                except Exception:
                    pass
            try:
                account_dir.rmdir()
            except OSError:
                pass

        if removed > 0:
            freed_mb = freed_bytes / (1024 * 1024)
            print(f"  [미디어 정리] {removed}개 파일 삭제 ({freed_mb:.1f}MB 확보)")
        else:
            print("  [미디어 정리] 삭제할 파일 없음")
    except Exception as e:
        print(f"  [미디어 정리] 오류 (무시): {e}")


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


def run_instagram_daily_for_date(
    date_arg: str,
    save_keywords: bool = False,
    *,
    instagram_targets: list[str] | None = None,
    teams_webhook_url: str | None = None,
    title_override: str | None = None,
    deep_link: str | None = None,
    brand_id: str | None = None,
    review_expressions: list | None = None,
    chat_webhook_url: str | None = None,
) -> bool:
    """Instagram 일일 인사이트를 지정 날짜로 실행합니다.

    `run_instagram_daily.py`는 외부에서 호출될 수 있으므로, 실패 시 `RuntimeError`/`ValueError`를 발생시키고
    호출 측(main.py)에서 처리하도록 합니다.

    Args:
        date_arg: "yesterday" | "today" | ISO 날짜 (예: "2026-03-14")
        save_keywords: 전체 키워드를 CSV로 저장할지 여부
        instagram_targets: 브랜드별 계정 목록. None이면 .env의 INSTAGRAM_TARGETS. 빈 리스트면 인스타 단계 스킵.
        teams_webhook_url: 브랜드별 웹훅. None이면 TEAMS_WEBHOOK_URL.
        title_override: Teams 카드 제목.
        deep_link: Teams 카드 '채널로 이동' 버튼 URL. None이면 전역 LABS_DEEP_LINK.
        brand_id: 주목 영상 선정 등 Gemini 프롬프트 브랜드 분기(PIPELINE id).
        chat_webhook_url: 같은 카드를 추가로 보낼 채팅방 웹훅(통합 모드 브랜드). None이면 한 곳만.

    Returns:
        실제 Teams 전송을 시도했으면 True, 전송할 데이터가 없어 종료되면 False
    """
    if instagram_targets is not None and len(instagram_targets) == 0:
        print("  [Instagram] instagram_targets가 비어 있어 건너뜁니다.")
        return False

    targets = list(instagram_targets) if instagram_targets is not None else list(INSTAGRAM_TARGETS)

    # DB에 저장된 최신 토큰을 os.environ에 반영하고, 필요하면 갱신까지 수행
    from src.token_refresh import ensure_valid_token
    try:
        ensure_valid_token()
    except Exception as e:
        print(f"  [Instagram] 토큰 검증/갱신 실패 (기존 토큰으로 계속): {e}")

    if not get_instagram_token() or not INSTAGRAM_USER_ID or not targets:
        raise RuntimeError("INSTAGRAM_ACCESS_TOKEN, INSTAGRAM_USER_ID, INSTAGRAM_TARGETS(또는 인자)가 필요합니다.")

    now = datetime.now(KST)
    if date_arg == "yesterday":
        target_date = (now - timedelta(days=1)).date()
    elif date_arg == "today":
        target_date = now.date()
    else:
        try:
            target_date = date.fromisoformat(date_arg)
        except ValueError as e:
            raise ValueError(f"잘못된 날짜 형식: {date_arg} (예: 2026-03-14)") from e

    print("=" * 50)
    print(f"  Instagram 일일 인사이트 ({target_date})")
    print("=" * 50)
    print(f"  대상: {targets}")
    print()

    t0 = time.perf_counter()
    merged, daily_df = fetch_posts_by_date(target_date, targets=targets)
    t_fetch = time.perf_counter() - t0
    print(f"  [소요] fetch_posts_by_date: {t_fetch:.1f}초")

    try:
        return _run_insights_and_send(
            daily_df, targets, target_date, save_keywords,
            teams_webhook_url, title_override, deep_link, brand_id,
            t_fetch, review_expressions, chat_webhook_url,
        )
    finally:
        _cleanup_insta_media(targets)


def _card_webhooks(teams_webhook_url, chat_webhook_url=None) -> list[str]:
    """카드를 보낼 웹훅 목록: 채널방(teams_webhook_url, 없으면 전역) + 채팅방(chat_webhook_url). 중복 제거."""
    hooks = []
    for h in ((teams_webhook_url or "").strip() or TEAMS_WEBHOOK_URL, (chat_webhook_url or "").strip()):
        if h and h not in hooks:
            hooks.append(h)
    return hooks


def _send_card_to_all(posts_df, insights, hooks, title_override, deep_link) -> bool:
    """같은 인스타 카드를 hooks 전부에 보낸다. 한 곳이라도 성공하면 True."""
    if not hooks:
        return bool(send_instagram_daily_insights(
            posts_df, insights, webhook_url=None, title_override=title_override, deep_link=deep_link,
        ))
    sent_any = False
    for hook in hooks:
        ok = send_instagram_daily_insights(
            posts_df, insights, webhook_url=hook, title_override=title_override, deep_link=deep_link,
        )
        sent_any = sent_any or bool(ok)
    return sent_any


def send_review_only_card(
    review_expressions,
    teams_webhook_url=None,
    title_override=None,
    deep_link: str | None = None,
    chat_webhook_url: str | None = None,
) -> bool:
    """인스타 인사이트가 없을 때(0건/추출 실패) 리뷰 인상표현만으로 카드를 전송.

    통합 모드에서 '둘 중 하나만 성공해도 알림이 가도록' 하기 위한 폴백.
    """
    review_expressions = review_expressions or []
    if not review_expressions:
        return False
    hooks = _card_webhooks(teams_webhook_url, chat_webhook_url)
    ok = _send_card_to_all(
        pd.DataFrame(),
        {"review_expressions": review_expressions},
        hooks,
        title_override,
        deep_link,
    )
    print(f"  Teams 전송 완료 (리뷰 단독, {len(hooks)}곳)" if ok else "  Teams 전송 실패 (웹훅 URL 확인)")
    return bool(ok)


def _run_insights_and_send(
    daily_df, targets, target_date, save_keywords,
    teams_webhook_url, title_override, deep_link, brand_id,
    t_fetch, review_expressions=None, chat_webhook_url=None,
) -> bool:
    review_expressions = review_expressions or []
    if daily_df.empty:
        # 인스타 게시물이 0건이어도 리뷰 인상표현이 있으면 리뷰 단독 카드로 전송.
        # (둘 중 하나만 성공해도 알림이 가도록)
        if review_expressions:
            print("  당일 게시물 없음 → 리뷰 인상표현만 단독 전송 시도")
            return send_review_only_card(
                review_expressions, teams_webhook_url, title_override, deep_link,
                chat_webhook_url=chat_webhook_url,
            )
        print("  당일 게시물 없음. 종료.")
        return False

    print(f"\n  {target_date} 올라온 게시물 {len(daily_df)}건")
    print("  인사이트 추출 중...")
    t0 = time.perf_counter()
    keyword_top_n = None if save_keywords else 15
    try:
        insights = extract_insights_for_posts(
            daily_df, keyword_top_n=keyword_top_n, brand_id=brand_id
        )
    except Exception as e:
        # 인스타 인사이트 추출 실패(예: Gemini 오류) → 리뷰 인상표현만이라도 전송.
        print(f"  [인스타 인사이트] 추출 실패: {str(e).split(chr(10))[0][:160]}")
        if review_expressions:
            print("  → 리뷰 인상표현만 단독 전송 시도")
            return send_review_only_card(
                review_expressions, teams_webhook_url, title_override, deep_link,
                chat_webhook_url=chat_webhook_url,
            )
        raise
    t_insights = time.perf_counter() - t0
    has_keywords = insights.get("keywords") is not None and not insights.get("keywords").empty
    has_notable = insights.get("notable") is not None and not insights.get("notable").empty
    print(f"  인사이트 추출 완료 (키워드: {has_keywords}, 주목영상: {has_notable})")
    if insights.get("extraction_warning"):
        print(f"  [경고] {insights['extraction_warning']}")
    print(f"  [소요] extract_insights_for_posts: {t_insights:.1f}초")

    if save_keywords and insights.get("keywords") is not None and not insights["keywords"].empty:
        kw_path = Path(__file__).parent / "data" / f"instagram_keywords_{target_date}.csv"
        kw_path.parent.mkdir(exist_ok=True)
        insights["keywords"].to_csv(kw_path, index=False, encoding="utf-8-sig")
        print(f"  전체 키워드 저장: {kw_path} ({len(insights['keywords'])}개)")

    # 게시물별 추출 텍스트(content_text) 저장: 전사+OCR 품질 확인용
    try:
        content_text_by_media_id = insights.get("content_text_by_media_id") or {}
        if content_text_by_media_id:
            data_dir = BASE_DIR / "data"
            data_dir.mkdir(exist_ok=True)
            # 트렌드 표현이 어떤 게시물에서 검출됐는지 간단 매핑
            verified_exprs = [
                (e.get("expression") or "").strip()
                for e in (insights.get("trend_expressions") or [])
                if e.get("verified") and (e.get("expression") or "").strip()
            ]

            rows = []
            for _, row in daily_df.iterrows():
                media_id = str(row.get("media_id", "") or "").strip()
                if not media_id:
                    continue
                txt = str(content_text_by_media_id.get(media_id, "") or "").strip()
                matched = []
                if txt and verified_exprs:
                    for expr in verified_exprs:
                        if expr in txt:
                            matched.append(expr)
                rows.append({
                    "account": row.get("account", ""),
                    "media_id": media_id,
                    "timestamp": row.get("timestamp", ""),
                    "media_type": row.get("media_type", ""),
                    "like_count": int(row.get("like_count", 0) or 0),
                    "comments_count": int(row.get("comments_count", 0) or 0),
                    "permalink": row.get("permalink", ""),
                    "caption": str(row.get("caption", "") or ""),
                    "content_text": txt,
                    "matched_trend_expressions": ", ".join(matched),
                })

            if rows:
                df_out = pd.DataFrame(rows)
                csv_path = data_dir / f"instagram_content_text_{target_date}.csv"
                df_out.to_csv(csv_path, index=False, encoding="utf-8-sig")
                print(f"  게시물별 content_text 저장: {csv_path.name} ({len(df_out)}건)")

                txt_path = data_dir / f"instagram_content_text_{target_date}.txt"
                with open(txt_path, "w", encoding="utf-8") as f:
                    for r in rows:
                        f.write("=" * 80 + "\n")
                        f.write(f"@{r.get('account','')} | {r.get('media_type','')} | ♥{r.get('like_count',0)} 💬{r.get('comments_count',0)}\n")
                        f.write(f"{r.get('permalink','')}\n")
                        if r.get("matched_trend_expressions"):
                            f.write(f"[matched] {r.get('matched_trend_expressions')}\n")
                        f.write("\n[caption]\n")
                        f.write((r.get("caption","") or "").strip() + "\n")
                        f.write("\n[content_text]\n")
                        f.write((r.get("content_text","") or "").strip() + "\n")
                        f.write("\n")
                print(f"  게시물별 content_text TXT 저장: {txt_path.name}")
    except Exception as ex:
        print(f"  [경고] 게시물별 content_text 저장 실패: {ex}")

    # 트렌드 어구 검증 결과 저장 (원문 출처 확인 여부 + 스니펫)
    trend_expressions = insights.get("trend_expressions") or []
    if trend_expressions:
        data_dir = BASE_DIR / "data"
        data_dir.mkdir(exist_ok=True)
        report_path = data_dir / f"instagram_trend_expressions_{target_date}.json"
        payload = {
            "date": str(target_date),
            "scripted_texts_count": insights.get("scripted_texts_count", 0),
            "expressions": [
                {
                    "expression": e.get("expression"),
                    "reason": e.get("reason"),
                    "verified": e.get("verified", False),
                    "source_snippet": e.get("source_snippet"),
                }
                for e in trend_expressions
            ],
        }
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            print(f"  트렌드 어구 검증 결과 저장: {report_path.name}")
        except Exception as ex:
            print(f"  [경고] 트렌드 어구 결과 저장 실패: {ex}")

    t0 = time.perf_counter()
    selected = pick_top_for_teams(daily_df, insights)
    t_pick = time.perf_counter() - t0
    print(f"  [소요] pick_top_for_teams: {t_pick:.1f}초")

    review_expressions = review_expressions or []
    if review_expressions:
        insights["review_expressions"] = review_expressions

    if (
        not has_keywords
        and selected.empty
        and not review_expressions
        and not insights.get("extraction_warning")
    ):
        print("  Teams 전송할 내용 없음.")
        return False

    t0 = time.perf_counter()
    hooks = _card_webhooks(teams_webhook_url, chat_webhook_url)
    ok = _send_card_to_all(selected, insights, hooks, title_override, deep_link)
    if len(hooks) > 1:
        print(f"  [Teams] 같은 카드를 {len(hooks)}곳(채널방+채팅방)으로 전송")
    t_send = time.perf_counter() - t0
    print(f"  [소요] send_instagram_daily_insights: {t_send:.1f}초")

    if ok:
        print("  Teams 전송 완료")
    else:
        print("  Teams 전송 실패 (웹훅 URL 확인)")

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

    # 벤치마크 기록 실패(디스크 등)가 '인스타 실패'로 오인되지 않도록 격리.
    try:
        bench_path = Path(__file__).parent / "data" / "instagram_benchmark.txt"
        bench_path.parent.mkdir(exist_ok=True)
        with open(bench_path, "a", encoding="utf-8") as f:
            f.write(f"\n--- {datetime.now(KST).strftime('%Y-%m-%d %H:%M')} ({target_date}, {len(daily_df)}건) ---\n")
            f.write(summary + "\n")
    except Exception as ex:
        print(f"  [경고] 벤치마크 기록 실패: {ex}")

    return bool(ok)


def main():
    from src import db
    db.init_tables()

    args = parse_args()
    try:
        run_instagram_daily_for_date(args.date, save_keywords=args.save_keywords)
    except Exception as e:
        print(str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
