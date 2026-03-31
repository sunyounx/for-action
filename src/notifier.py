import json
from datetime import datetime

import pandas as pd
import requests

from src.config import DISABLE_TEAMS_SEND, LABS_DEEP_LINK, TEAMS_WEBHOOK_URL, TEAMS_WEBHOOK_URL_NOTIFY


def _teams_send_disabled() -> bool:
    if DISABLE_TEAMS_SEND:
        print("[Teams] DISABLE_TEAMS_SEND=1 → 전송을 모두 건너뜁니다.")
        return True
    return False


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
    copies=None,
    brand_label: str | None = None,
    deep_link: str | None = None,
    exclude_expressions: bool = False,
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
    if not exclude_expressions:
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

    # AI 카피 (핵심 2개 페르소나)
    TEAMS_PERSONAS = {"광고 카피라이터", "숏폼 영상 후킹"}
    if copies:
        copy_items = []
        for persona, text in copies.items():
            if persona not in TEAMS_PERSONAS or "[오류]" in text:
                continue
            lines = [l.strip() for l in text.split("\n") if l.strip()][:3]
            copy_items.append({
                "type": "TextBlock",
                "text": f"**{persona}**",
                "weight": "Bolder",
                "spacing": "Medium",
                "size": "Small",
            })
            for i, line in enumerate(lines, 1):
                clean = line.lstrip("0123456789.) ")
                copy_items.append({
                    "type": "TextBlock",
                    "text": f"{i}. {clean}",
                    "wrap": True,
                    "spacing": "Small",
                })
        if copy_items:
            body.append(_section("✍️  AI 생성 카피", copy_items))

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

    try:
        payload = json.dumps(card)
        print(f"  [Expressions card] payload size: {len(payload):,} bytes")
        response = requests.post(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        if response.status_code in (200, 202):
            print(f"  [Expressions] 서브 웹훅 전송 성공 (HTTP {response.status_code})")
            return True
        print(f"  [Expressions] 서브 웹훅 실패: HTTP {response.status_code} {response.text[:200]}")
        return False
    except Exception as e:
        print(f"  [Expressions] 서브 웹훅 예외: {e}")
        return False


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
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": inner,
        }],
    }

    try:
        r = requests.post(url, data=json.dumps(card), headers={"Content-Type": "application/json"}, timeout=30)
        return r.status_code in (200, 202)
    except Exception:
        return False


def send_instagram_daily_insights(
    posts_df,
    insights: dict,
    webhook_url=None,
    title_override=None,
    deep_link: str | None = None,
):
    """인스타그램 일일 인사이트: 트렌드 키워드 + 주목할 만한 영상 → Teams 전송."""
    if _teams_send_disabled():
        return False
    url = webhook_url or TEAMS_WEBHOOK_URL
    if not url:
        return False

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

    if len(body) <= 1:
        return False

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
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": inner,
        }],
    }

    try:
        r = requests.post(url, data=json.dumps(card), headers={"Content-Type": "application/json"}, timeout=30)
        return r.status_code in (200, 202)
    except Exception:
        return False


def send_error_to_teams(
    error_message: str,
    *,
    webhook_url: str | None = None,
    deep_link: str | None = None,
    brand_label: str | None = None,
) -> bool:
    """파이프라인 오류 발생 시 Teams에 알림을 보냅니다. 브랜드별 웹훅·딥링크 지원."""
    if _teams_send_disabled():
        return False
    url = (webhook_url or "").strip() or TEAMS_WEBHOOK_URL
    if not url:
        return False

    today = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = (
        f"[오류] {brand_label} · 키워드 자동화 실패 ({today})"
        if (brand_label or "").strip()
        else f"[오류] 키워드 자동화 실패 ({today})"
    )
    inner = _apply_labs_channel_actions(
        {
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

    try:
        requests.post(
            url,
            data=json.dumps(card),
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
    except Exception:
        pass

    return True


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

    try:
        r = requests.post(url, json=payload, timeout=20)
        return r.status_code in (200, 202)
    except Exception:
        return False


def send_to_teams(
    analysis_results,
    copies=None,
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
        copies,
        brand_label=brand_label,
        deep_link=deep_link,
        exclude_expressions=exclude_expressions,
    )

    try:
        payload = json.dumps(card)
        print(f"  [Card] payload size: {len(payload):,} bytes")
        response = requests.post(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            timeout=30,
        )

        if response.status_code in (200, 202):
            print(f"\n  Teams 전송 성공 (HTTP {response.status_code})")
            return True
        else:
            print(f"\n  [오류] Teams 전송 실패: HTTP {response.status_code}")
            print(f"  응답: {response.text[:200]}")
            return False

    except Exception as e:
        print(f"\n  [오류] Teams 전송 중 예외 발생: {e}")
        return False
