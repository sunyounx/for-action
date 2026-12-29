import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from src.config import (
    DISABLE_TEAMS_SEND,
    ERROR_DEEP_LINK,
    ERROR_WEBHOOK_URL,
    LABS_DEEP_LINK,
    TEAMS_WEBHOOK_URL,
    TEAMS_WEBHOOK_URL_NOTIFY,
)


def _teams_send_disabled() -> bool:
    if DISABLE_TEAMS_SEND:
        print("[Teams] DISABLE_TEAMS_SEND=1 → 전송을 모두 건너뜁니다.")
        return True
    return False


class TeamsQueueError(RuntimeError):
    """defer(지연 전송) 모드에서 DB 큐(pending_teams) 적재가 실패했을 때 발생.

    즉시 전송으로 폴백하지 않고(06시 본문 조기 발송 방지) 예외를 던져,
    호출부(브랜드 루프)가 버그방 에러 알림으로 승격하도록 한다.
    """


def _defer_enabled() -> bool:
    """TEAMS_DEFER=1 이면 즉시 전송 대신 DB 큐(pending_teams)에 적재.

    '아침 6시에 계산 → 11시에 일괄 전송' 2단계 분리를 위한 스위치.
    (계산 단계는 작업 시간이 1~4시간으로 들쭉날쭉하므로, 전송 시각만 11시로 고정)
    """
    return (os.getenv("TEAMS_DEFER", "") or "").strip().lower() in ("1", "true", "yes", "on")


SLACK_PREFIX = "slack:"
FLUSH_MAX_TRIES = 3
SLACK_SKIP_SECTIONS = ("핵심 키워드", "의미적 신규 표현")
SLACK_MAX_TEXTS = 5
SLACK_MAX_KEYWORDS = 10


def _slack_api(channel: str, text: str, thread_ts: str | None = None,
               blocks: list | None = None, broadcast: bool = False) -> str:
    """메시지를 올리고 ts를 돌려준다. Slack은 실패해도 HTTP 200 + ok:false로 답한다."""
    body = {"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": False}
    if thread_ts:
        body["thread_ts"] = thread_ts
    if blocks:
        body["blocks"] = blocks
    if broadcast:
        body["reply_broadcast"] = True
    r = requests.post(
        "https://slack.com/api/chat.postMessage",
        json=body,
        headers={"Authorization": f"Bearer {os.getenv('SLACK_BOT_TOKEN', '').strip()}"},
        timeout=30,
    )
    res = r.json()
    if not res.get("ok"):
        raise RuntimeError(f"Slack {res.get('error')}")
    return res["ts"]


def _slack_esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _slack_section(el: dict) -> tuple[str, list[str], list[tuple[str, str]]]:
    """카드 구획 하나 → (제목, 키워드, [(표현, 설명)])."""
    title, keywords, texts = "", [], []
    items = list(el.get("items", [el]))
    while items:
        it = items.pop(0)
        if it["type"] == "ColumnSet":
            items = [c for col in it["columns"] for c in col["items"]] + items
        elif it["type"] == "FactSet":
            keywords += [str(f["title"]) for f in it["facts"]]
        elif it["type"] == "TextBlock":
            text = str(it.get("text", ""))
            if it.get("weight") == "Bolder" and not title:
                title = " ".join(text.split())
            elif it.get("isSubtle") and texts:
                texts[-1] = (texts[-1][0], text)
            else:
                texts.append((re.sub(r"^(💎|🆕)\s*", "", text), ""))
    return title, keywords, texts


def _slack_blocks(card: dict, day: str) -> tuple[str, list[dict]]:
    """Adaptive Card(message) → (알림용 제목, Block Kit 블록).

    Slack 에는 표현 SLACK_MAX_TEXTS개와 키워드 한 줄만 싣는다. section 블록은 길면 '자세히 표시'로
    접혀서 rich_text 를 쓴다.
    """
    def span(text: str, bold: bool = False) -> dict:
        return {"type": "text", "text": text, **({"style": {"bold": True}} if bold else {})}

    def line(*spans: dict) -> dict:
        return {"type": "rich_text_section", "elements": list(spans)}

    head, *rest = card["attachments"][0]["content"]["body"]
    title = " ".join(str(head.get("items", [head])[0].get("text", "")).split())
    if "인스타그램" in title:
        title = f"📱 {day} 인스타그램"
    elif "키워드 & 카피 인사이트" in title:
        title = f"📊 {day} 리뷰"
    expressions, keyword_lines = [], []
    for name, keywords, texts in map(_slack_section, rest):
        if any(skip in name for skip in SLACK_SKIP_SECTIONS):
            continue
        if texts:
            expressions.append({"type": "rich_text", "elements": [
                line(span(name, True)),
                {"type": "rich_text_list", "style": "bullet", "elements": [
                    line(span(t, True), span(f"\n{why}")) if why else line(span(t))
                    for t, why in texts[:SLACK_MAX_TEXTS] if t]},
            ]})
        if keywords:
            keyword_lines.append({"type": "rich_text", "elements": [
                line(span(name, True), span("\n" + " · ".join(keywords[:SLACK_MAX_KEYWORDS])))]})
    header = {"type": "header", "text": {"type": "plain_text", "text": title[:150]}}
    return title, [header, *expressions, *keyword_lines]


def _slack_thread(channel: str, day: str) -> str:
    """이 채널의 부모 글 ts. 부모 글은 한 번만 올리고 날마다 댓글을 쌓는다.

    댓글이 달려도 부모 글은 아래로 내려오지 않아, 그날 첫 전송 때 짧은 알림 댓글을 채널에도 띄운다.
    """
    from src import db

    _cols, rows = db.execute("SELECT ts, day FROM slack_threads WHERE channel = %s", (channel,), fetch=True)
    if not rows:
        ts = _slack_api(channel, "📊 *리뷰·인스타 인사이트*\n매일 11시에 댓글로 올라옵니다.")
        db.execute("INSERT INTO slack_threads (channel, ts, day) VALUES (%s, %s, %s)", (channel, ts, day))
        return ts
    ts, last_day = rows[0]
    if last_day != day:
        _slack_api(channel, f"📊 *{day} 리뷰·인스타 인사이트*\n댓글로 올라왔습니다.", thread_ts=ts, broadcast=True)
        db.execute("UPDATE slack_threads SET day = %s WHERE channel = %s", (day, channel))
    return ts


def _deliver(url: str, payload: dict) -> bool:
    """url이 'slack:<채널 ID>'면 그 채널의 부모 글에 댓글로, 아니면 Teams 웹훅으로 보낸다."""
    if url.startswith(SLACK_PREFIX):
        channel = url[len(SLACK_PREFIX):]
        now = datetime.now(ZoneInfo("Asia/Seoul"))
        day = f"{now.month}/{now.day}"
        title, blocks = _slack_blocks(payload, day)
        _slack_api(channel, _slack_esc(title), thread_ts=_slack_thread(channel, day), blocks=blocks)
        return True
    r = requests.post(
        url, data=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=30
    )
    if r.status_code not in (200, 202):
        print(f"  [전송] HTTP {r.status_code}")
        return False
    return True


def _post_or_defer(url: str, payload: dict, label: str = "teams") -> bool:
    """defer 모드면 payload를 DB 큐에 적재(나중에 flush_pending_teams로 전송), 아니면 즉시 POST.

    반환값은 기존 send_* 함수들과 동일하게 '성공(또는 적재 성공) 여부' bool.
    """
    if not url:
        return False
    if _defer_enabled():
        try:
            from src import db

            db.execute(
                "INSERT INTO pending_teams (webhook_url, payload, label, created_at) VALUES (%s, %s, %s, %s)",
                (url, json.dumps(payload), label, datetime.now().isoformat()),
            )
            print(f"  [Teams 지연] '{label}' 큐 적재 완료 (11시 일괄 전송 대기)")
            return True
        except Exception as e:
            # defer 모드에서는 즉시 전송으로 폴백하지 않고(06시 본문 조기 발송 방지),
            # 예외를 던져 호출부(브랜드 루프)가 버그방 에러 알림으로 승격하게 한다.
            # → "defer 중 즉시 전송 0건" 보장 + DB 장애/적재 실패가 조용히 묻히지 않음.
            print(f"  [Teams 지연] '{label}' 큐 적재 실패 → 예외 승격(즉시 전송 안 함): {e}")
            raise TeamsQueueError(f"Teams 큐 적재 실패 (label={label}): {e}") from e
    try:
        return _deliver(url, payload)
    except Exception as e:
        print(f"  [Teams] 전송 예외: {e}")
        return False


def flush_pending_teams(reclaim_stale_minutes: int = 10) -> int:
    """DB 큐(pending_teams)에 쌓인 payload를 적재 순서대로 전송하고, 성공 건은 삭제.

    11시 전송 잡(_send_job)에서 호출. 전송 성공 건수를 반환합니다.

    **단일 소비자 보장(중복 전송 방지):** 한 행씩 `FOR UPDATE SKIP LOCKED`로 원자적으로 선점
    (status='pending' → 'sending')한 뒤 전송한다. flush가 동시에 두 번 돌아도(다중 worker·재시작
    중복 스케줄러·수동 flush 겹침) 같은 행을 두 소비자가 잡지 못하므로 같은 카드가 중복 발송되지 않는다.
    - 전송 성공: 행 삭제
    - 전송 실패: status='pending'으로 되돌려 재시도. 한 flush에서 FLUSH_MAX_TRIES번까지, 이후는 다음 flush
    - 전송 도중 프로세스가 죽어 'sending'으로 남은 행: reclaim_stale_minutes 경과 시 다시 'pending' 복구
    """
    if _teams_send_disabled():
        return 0
    from src import db

    # 죽은 flush가 남긴 'sending' 행을 일정 시간 후 재시도 대상으로 복구
    db.execute(
        "UPDATE pending_teams SET status='pending' "
        "WHERE status='sending' AND (claimed_at IS NULL OR claimed_at < %s)",
        ((datetime.now() - timedelta(minutes=reclaim_stale_minutes)).isoformat(),),
    )

    sent = 0
    # 계속 실패하는 행(예: Slack 채널에 봇이 없음)을 끝없이 다시 잡으면 뒤의 카드가 못 나간다.
    fails: Counter = Counter()
    while True:
        # 한 행을 원자적으로 선점: 다른 flush가 같은 행을 잡지 못하도록 SKIP LOCKED
        _cols, rows = db.execute(
            "UPDATE pending_teams SET status='sending', claimed_at=%s "
            "WHERE id = ("
            "  SELECT id FROM pending_teams WHERE status='pending' AND id <> ALL(%s) "
            "  ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
            ") RETURNING id, webhook_url, payload, label",
            (datetime.now().isoformat(), [i for i, n in fails.items() if n >= FLUSH_MAX_TRIES]),
            fetch=True,
        )
        if not rows:
            break
        rid, url, payload_str, label = rows[0]
        try:
            if _deliver(url, json.loads(payload_str)):
                db.execute("DELETE FROM pending_teams WHERE id = %s", (rid,))
                sent += 1
                print(f"  [Teams flush] '{label}' 전송 완료 (id={rid})")
            else:
                fails[rid] += 1
                db.execute("UPDATE pending_teams SET status='pending' WHERE id = %s", (rid,))
                print(f"  [Teams flush] '{label}' 실패 (id={rid}, 큐 복구)")
        except Exception as e:
            fails[rid] += 1
            db.execute("UPDATE pending_teams SET status='pending' WHERE id = %s", (rid,))
            print(f"  [Teams flush] id={rid} 전송 오류: {e} (큐 복구)")
        time.sleep(0.3)
    return sent


def _effective_deep_link(explicit: str | None) -> str:
    """브랜드별 deep_link 우선, 없으면 전역 LABS_DEEP_LINK."""
    s = (explicit or "").strip()
    if s:
        return s
    return (LABS_DEEP_LINK or "").strip()


def _apply_labs_channel_actions(card_content: dict, deep_link: str | None = None) -> dict:
    """deep_link 또는 LABS_DEEP_LINK가 있으면 Adaptive Card에 채널 이동 버튼을 붙입니다."""
    link = _effective_deep_link(deep_link)
    if not link:
        return card_content
    out = dict(card_content)
    out["actions"] = [
        {"type": "Action.OpenUrl", "title": "👉 해당 채널로 이동", "url": link},
    ]
    return out


def _section(title, items, icon="▪"):
    """섹션 하나를 Container로 구성합니다."""
    return {
        "type": "Container",
        "separator": True,
        "spacing": "Medium",
        "items": [
            {
                "type": "TextBlock",
                "text": title,
                "weight": "Bolder",
                "size": "Medium",
                "spacing": "Small",
            },
            *items,
        ],
    }


def _build_message(
    analysis_results,
    brand_label: str | None = None,
    deep_link: str | None = None,
    exclude_expressions: bool = False,  # deprecated, kept for backward compat
):
    """분석 결과를 Teams Adaptive Card 형식으로 구성합니다."""
    today = datetime.now().strftime("%Y-%m-%d")
    title = (
        f"📊  {brand_label} · 키워드 & 카피 인사이트"
        if (brand_label or "").strip()
        else "📊  키워드 & 카피 인사이트 리포트"
    )

    body = [
        {
            "type": "Container",
            "style": "emphasis",
            "bleed": True,
            "items": [
                {
                    "type": "TextBlock",
                    "text": title,
                    "size": "Large",
                    "weight": "Bolder",
                    "horizontalAlignment": "Center",
                },
                {
                    "type": "TextBlock",
                    "text": today,
                    "horizontalAlignment": "Center",
                    "isSubtle": True,
                    "spacing": "None",
                },
            ],
        },
    ]

    # 핵심 키워드 + 트렌드 키워드 (각각 독립 Container — ColumnSet 시 카드 한도로 두 번째 열 잘림 방지)
    left_col = []
    right_col = []

    if "tfidf" in analysis_results:
        top10 = analysis_results["tfidf"].head(10)
        facts = [
            {"title": row["keyword"], "value": f"{row['tfidf_score']*100:.1f}%"}
            for _, row in top10.iterrows()
        ]
        left_col = _section("🔑  핵심 키워드 (TF-IDF)", [
            {"type": "FactSet", "facts": facts},
        ])["items"]

    if "unusual_keywords" in analysis_results and isinstance(
        analysis_results["unusual_keywords"], pd.DataFrame
    ) and not analysis_results["unusual_keywords"].empty:
        uk_top10 = analysis_results["unusual_keywords"].head(10)
        uk_facts = [
            {"title": row["keyword"], "value": f"{row['idf']}배"}
            for _, row in uk_top10.iterrows()
        ]
        right_col = _section("📈  오늘의 트렌드 키워드", [
            {"type": "FactSet", "facts": uk_facts},
        ])["items"]

    if left_col:
        body.append({"type": "Container", "separator": True, "spacing": "Medium", "items": left_col})
    if right_col:
        body.append({"type": "Container", "separator": True, "spacing": "Medium", "items": right_col})

    # AI가 뽑은 인상적인 표현
    if "llm_expressions" in analysis_results and analysis_results["llm_expressions"]:
        top5 = analysis_results["llm_expressions"][:10]
        items = [
            {
                "type": "TextBlock",
                "text": f"💎  {item['expression']}",
                "wrap": True,
                "spacing": "Small",
            }
            for item in top5
        ]
        body.append(_section("✨  오늘의 인상적인 표현", items))

    # 의미적 신규 표현 (벡터 유사도 기반)
    if "novel_expressions" in analysis_results and analysis_results["novel_expressions"]:
        top5 = analysis_results["novel_expressions"][:10]
        items = [
            {
                "type": "TextBlock",
                "text": f"🆕  {item['phrase']}",
                "wrap": True,
                "spacing": "Small",
            }
            for item in top5
        ]
        body.append(_section("🔍  의미적 신규 표현", items))

    inner = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
    }
    card = {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": inner,
            }
        ],
    }

    return card


def send_expressions_to_chat(
    analysis_results,
    webhook_url: str,
    brand_label: str | None = None,
    deep_link: str | None = None,
) -> bool:
    """인상적인 표현만 담은 Adaptive Card를 서브(채팅) 웹훅으로 전송합니다."""
    if _teams_send_disabled():
        return False
    url = (webhook_url or "").strip()
    if not url:
        return False
    exprs = analysis_results.get("llm_expressions") if isinstance(analysis_results, dict) else None
    if not exprs:
        return False

    today = datetime.now().strftime("%Y-%m-%d")
    title = (
        f"✨  {brand_label} · 오늘의 인상적인 표현"
        if (brand_label or "").strip()
        else "✨  오늘의 인상적인 표현"
    )
    top = analysis_results["llm_expressions"][:10]
    items = [
        {
            "type": "TextBlock",
            "text": f"💎  {item['expression']}",
            "wrap": True,
            "spacing": "Small",
        }
        for item in top
    ]
    body = [
        {
            "type": "Container",
            "style": "emphasis",
            "bleed": True,
            "items": [
                {
                    "type": "TextBlock",
                    "text": title,
                    "size": "Large",
                    "weight": "Bolder",
                    "horizontalAlignment": "Center",
                },
                {
                    "type": "TextBlock",
                    "text": today,
                    "horizontalAlignment": "Center",
                    "isSubtle": True,
                    "spacing": "None",
                },
            ],
        },
        _section("✨  오늘의 인상적인 표현", items),
    ]
    inner = _apply_labs_channel_actions(
        {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "body": body,
        },
        deep_link=deep_link,
    )
    card = {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": inner,
            }
        ],
    }

    sz = len(json.dumps(card))
    print(f"  [Expressions card] payload size: {sz:,} bytes")
    if sz > 28000:
        print("  [경고] payload 28KB 초과")
    ok = _post_or_defer(url, card, label="expressions")
    print(f"  [Expressions] 서브 웹훅 {'전송/적재 성공' if ok else '실패'}")
    return ok


def send_instagram_new_posts(
    new_posts_df,
    webhook_url=None,
    title_override=None,
    deep_link: str | None = None,
):
    """인스타그램 신규 게시물을 Teams로 전송합니다."""
    if _teams_send_disabled():
        return False
    url = webhook_url or TEAMS_WEBHOOK_URL
    if not url or new_posts_df.empty:
        return False

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = title_override or "📱  인스타그램 신규 게시물"
    items = []
    for _, row in new_posts_df.iterrows():
        account = row.get("account", "")
        caption = str(row.get("caption", ""))[:150]
        if len(str(row.get("caption", ""))) > 150:
            caption += "..."
        permalink = row.get("permalink", "")
        like_count = row.get("like_count", 0)
        comments_count = row.get("comments_count", 0)
        media_type = row.get("media_type", "")

        block = {
            "type": "Container",
            "separator": True,
            "spacing": "Medium",
            "items": [
                {"type": "TextBlock", "text": f"**@{account}**", "weight": "Bolder", "size": "Medium"},
                {"type": "TextBlock", "text": caption, "wrap": True, "spacing": "Small"},
                {
                    "type": "FactSet",
                    "facts": [
                        {"title": "좋아요", "value": str(like_count)},
                        {"title": "댓글", "value": str(comments_count)},
                        {"title": "유형", "value": media_type},
                    ],
                },
                {"type": "TextBlock", "text": f"[게시물 보기]({permalink})", "wrap": True, "size": "Small"},
            ],
        }
        items.append(block)

    body = [
        {
            "type": "Container",
            "style": "emphasis",
            "bleed": True,
            "items": [
                {"type": "TextBlock", "text": title, "size": "Large", "weight": "Bolder", "horizontalAlignment": "Center"},
                {"type": "TextBlock", "text": now, "horizontalAlignment": "Center", "isSubtle": True, "spacing": "None"},
            ],
        },
        *items,
    ]

    inner = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
    }
    card = {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": inner,
        }],
    }

    return _post_or_defer(url, card, label="instagram")


def build_instagram_daily_insights_card(
    posts_df,
    insights: dict,
    title_override=None,
    deep_link: str | None = None,
) -> dict | None:
    """인스타그램 일일 인사이트 Adaptive Card(message)를 생성합니다. (전송 없음)

    렌더링할 내용이 없으면 None을 반환합니다. 무발송 검증/미리보기에 재사용합니다.
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = title_override or "📱 인스타그램 일일 인사이트"
    body = [
        {
            "type": "Container",
            "style": "emphasis",
            "bleed": True,
            "items": [
                {"type": "TextBlock", "text": title, "size": "Large", "weight": "Bolder", "horizontalAlignment": "Center"},
                {"type": "TextBlock", "text": now, "horizontalAlignment": "Center", "isSubtle": True, "spacing": "None"},
            ],
        },
    ]
    # 텍스트 추출 일부 실패 경고(extraction_warning)는 로그에만 남기고 카드에는 싣지 않는다.

    # 섹션 1: 트렌드 키워드 (리뷰처럼 2열 FactSet)
    keywords_df = insights.get("keywords")
    if isinstance(keywords_df, pd.DataFrame) and not keywords_df.empty:
        top15 = keywords_df.head(15)
        facts = [
            {"title": row.get("keyword", ""), "value": f"♥{row.get('like_sum', 0)} 💬{row.get('comment_sum', 0)} · {row.get('doc_count', 0)}건"}
            for _, row in top15.iterrows()
        ]
        mid = (len(facts) + 1) // 2
        left_facts = facts[:mid]
        right_facts = facts[mid:]
        columns = []
        if left_facts:
            columns.append({
                "type": "Column",
                "width": "1",
                "items": [{"type": "FactSet", "facts": left_facts}],
            })
        if right_facts:
            columns.append({
                "type": "Column",
                "width": "1",
                "items": [{"type": "FactSet", "facts": right_facts}],
            })
        body.append({
            "type": "Container",
            "separator": True,
            "spacing": "Medium",
            "items": [
                {"type": "TextBlock", "text": "🔑  트렌드 키워드", "weight": "Bolder", "size": "Medium", "spacing": "Small"},
                {"type": "ColumnSet", "columns": columns} if columns else {"type": "TextBlock", "text": "(없음)", "isSubtle": True},
            ],
        })

    # 섹션 1-2: 오늘의 트렌드 표현 (어구 단위)
    trend_expressions = insights.get("trend_expressions") or []
    if trend_expressions:
        items = [
            {"type": "TextBlock", "text": "📈 오늘의 트렌드 표현", "weight": "Bolder", "size": "Medium", "spacing": "Small"},
        ]
        for item in trend_expressions:
            expr = item.get("expression", "")
            reason = item.get("reason", "")
            if expr:
                items.append({"type": "TextBlock", "text": f"💎 {expr}", "wrap": True, "spacing": "Small"})
                if reason:
                    items.append({"type": "TextBlock", "text": reason, "wrap": True, "spacing": "None", "size": "Small", "isSubtle": True})
        body.append({"type": "Container", "separator": True, "spacing": "Medium", "items": items})

    # 섹션 1-3: 오늘의 인상적인 표현 (리뷰) — 통합 카드 전용
    review_expressions = insights.get("review_expressions") or []
    if review_expressions:
        items = [
            {"type": "TextBlock", "text": "✨ 오늘의 인상적인 표현 (리뷰)", "weight": "Bolder", "size": "Medium", "spacing": "Small"},
        ]
        for item in review_expressions[:5]:
            expr = (item.get("expression") or "").strip()
            reason = (item.get("reason") or "").strip()
            if not expr:
                continue
            items.append({"type": "TextBlock", "text": f"💎 {expr}", "wrap": True, "spacing": "Small"})
            if reason:
                items.append({"type": "TextBlock", "text": reason, "wrap": True, "spacing": "None", "size": "Small", "isSubtle": True})
        if len(items) > 1:
            body.append({"type": "Container", "separator": True, "spacing": "Medium", "items": items})

    if len(body) <= 1:
        return None

    inner = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
    }
    return {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": inner,
        }],
    }


def send_instagram_daily_insights(
    posts_df,
    insights: dict,
    webhook_url=None,
    title_override=None,
    deep_link: str | None = None,
):
    """인스타그램 일일 인사이트(+선택적 리뷰 인상표현) → Teams 전송."""
    if _teams_send_disabled():
        return False
    url = webhook_url or TEAMS_WEBHOOK_URL
    if not url:
        return False

    card = build_instagram_daily_insights_card(
        posts_df, insights, title_override=title_override, deep_link=deep_link
    )
    if not card:
        return False

    return _post_or_defer(url, card, label="instagram")


def send_error_to_teams(
    error_message: str,
    *,
    webhook_url: str | None = None,
    deep_link: str | None = None,
    brand_label: str | None = None,
) -> bool:
    """파이프라인 오류 발생 시 Teams에 알림을 보냅니다.

    ERROR_WEBHOOK_URL(버그방)이 설정돼 있으면 모든 오류를 그 채널로만 보냅니다.
    미설정 시 기존처럼 브랜드/전역 웹훅으로 폴백합니다. (오류 알림은 지연 없이 즉시 전송)
    """
    if _teams_send_disabled():
        return False
    url = ERROR_WEBHOOK_URL or (webhook_url or "").strip() or TEAMS_WEBHOOK_URL
    if not url:
        return False
    # 오류 카드 '채널 이동' 버튼: 버그방 딥링크 우선
    err_deep_link = ERROR_DEEP_LINK or deep_link

    today = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = (
        f"[오류] {brand_label} · 키워드 자동화 실패 ({today})"
        if (brand_label or "").strip()
        else f"[오류] 키워드 자동화 실패 ({today})"
    )
    inner = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {
                "type": "TextBlock",
                "size": "Large",
                "weight": "Bolder",
                "text": title,
                "color": "Attention",
            },
            {
                "type": "TextBlock",
                "text": error_message[:500],
                "wrap": True,
            },
        ],
    }
    card = {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": _apply_labs_channel_actions(inner, deep_link=err_deep_link),
            }
        ],
    }

    try:
        return _deliver(url, card)
    except Exception as e:
        print(f"  [에러알림] 버그방 전송 예외: {e}")
        return False


def build_simple_notify_payload(text: str, deep_link: str | None = None) -> dict:
    """send_simple_notify와 동일한 Teams message+AdaptiveCard 페이로드를 만듭니다 (전송 없음)."""
    inner = _apply_labs_channel_actions(
        {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "body": [
                {"type": "TextBlock", "text": text, "wrap": True, "weight": "Bolder"},
            ],
        },
        deep_link=deep_link,
    )
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": inner,
            }
        ],
    }


def send_simple_notify(
    text: str,
    webhook_url: str | None = None,
    deep_link: str | None = None,
) -> bool:
    if _teams_send_disabled():
        return False
    url = (webhook_url or TEAMS_WEBHOOK_URL_NOTIFY or "").strip()
    if not url:
        return False

    payload = build_simple_notify_payload(text, deep_link=deep_link)
    return _post_or_defer(url, payload, label="notify")


def send_to_teams(
    analysis_results,
    webhook_url: str | None = None,
    brand_label: str | None = None,
    deep_link: str | None = None,
    exclude_expressions: bool = False,
):
    """분석 결과를 Teams 채널에 전송합니다."""
    if _teams_send_disabled():
        return False
    url = (webhook_url or "").strip() or TEAMS_WEBHOOK_URL
    if not url:
        print("[Teams] TEAMS_WEBHOOK_URL(또는 인자 webhook_url)이 비어 있어 전송을 건너뜁니다.")
        return False

    print("=" * 50)
    print("  Phase 5: Teams 알림 전송")
    print("=" * 50)

    card = _build_message(
        analysis_results,
        brand_label=brand_label,
    )

    sz = len(json.dumps(card))
    print(f"  [Card] payload size: {sz:,} bytes")
    if sz > 28000:
        print("  [경고] payload 28KB 초과")
    ok = _post_or_defer(url, card, label="review")
    print("\n  Teams 전송/적재 성공" if ok else "\n  [오류] Teams 전송 실패")
    return ok
