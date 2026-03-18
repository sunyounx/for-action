import json
from datetime import datetime

import pandas as pd
import requests

from src.config import TEAMS_WEBHOOK_URL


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


def _build_message(analysis_results, copies=None):
    """분석 결과를 Teams Adaptive Card 형식으로 구성합니다."""
    today = datetime.now().strftime("%Y-%m-%d")

    body = [
        {
            "type": "Container",
            "style": "emphasis",
            "bleed": True,
            "items": [
                {
                    "type": "TextBlock",
                    "text": f"📊  키워드 & 카피 인사이트 리포트",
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

    # 핵심 키워드 + 트렌드 키워드 (나란히 배치)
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

    if left_col or right_col:
        columns = []
        if left_col:
            columns.append({
                "type": "Column",
                "width": "1",
                "items": [{"type": "Container", "separator": True, "spacing": "Medium", "items": left_col}],
            })
        if right_col:
            columns.append({
                "type": "Column",
                "width": "1",
                "items": [{"type": "Container", "separator": True, "spacing": "Medium", "items": right_col}],
            })
        if columns:
            body.append({"type": "ColumnSet", "columns": columns})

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

    card = {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": body,
                },
            }
        ],
    }

    return card


def send_instagram_new_posts(new_posts_df, webhook_url=None, title_override=None):
    """인스타그램 신규 게시물을 Teams로 전송합니다."""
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

    card = {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4", "body": body},
        }],
    }

    try:
        r = requests.post(url, data=json.dumps(card), headers={"Content-Type": "application/json"}, timeout=30)
        return r.status_code in (200, 202)
    except Exception:
        return False


def send_instagram_daily_insights(posts_df, insights: dict, webhook_url=None, title_override=None):
    """인스타그램 일일 인사이트: 트렌드 키워드 + 주목할 만한 영상 → Teams 전송."""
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

    # 섹션 2: 주목할 만한 영상 (영상 링크 밑에 해당 영상 트렌드 키워드)
    notable_df = posts_df if not posts_df.empty else pd.DataFrame()
    keywords_per_post = insights.get("keywords_per_post") or {}
    if isinstance(notable_df, pd.DataFrame) and not notable_df.empty:
        for _, row in notable_df.iterrows():
            account = row.get("account", "")
            cap_raw = str(row.get("caption", ""))
            caption = cap_raw[:50] + "..." if len(cap_raw) > 50 else cap_raw
            permalink = row.get("permalink", "")
            media_url = row.get("media_url", "") or ""
            like_count = row.get("like_count", 0)
            comments_count = row.get("comments_count", 0)
            media_type = row.get("media_type", "")
            reason = row.get("reason", "")
            media_id = str(row.get("media_id", ""))

            block_items = [
                {"type": "TextBlock", "text": f"**@{account}**", "weight": "Bolder", "size": "Medium"},
                {"type": "TextBlock", "text": caption, "wrap": True, "spacing": "Small", "isSubtle": True},
                {"type": "TextBlock", "text": f"♥{like_count} 💬{comments_count} · {media_type}", "wrap": True, "spacing": "None", "size": "Small", "isSubtle": True},
            ]
            if media_type != "VIDEO" and media_url:
                block_items.insert(2, {"type": "Image", "url": media_url, "size": "Medium", "spacing": "Small"})
            if reason:
                block_items.append({"type": "TextBlock", "text": f"**주목 이유:** {reason}", "wrap": True, "spacing": "Small"})
            block_items.append({"type": "TextBlock", "text": f"[보기]({permalink})", "wrap": True, "size": "Small"})

            # OCR+전사+프레임에서 추출한 트렌드 키워드 (영상 링크 밑에 표시)
            post_kws = keywords_per_post.get(media_id, [])
            if post_kws:
                block_items.append({"type": "TextBlock", "text": f"🔑  트렌드 키워드: {', '.join(post_kws)}", "wrap": True, "spacing": "Small", "size": "Small", "isSubtle": True})

            body.append({
                "type": "Container",
                "separator": True,
                "spacing": "Medium",
                "items": block_items,
            })

    if len(body) <= 1:
        return False

    card = {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4", "body": body},
        }],
    }

    try:
        r = requests.post(url, data=json.dumps(card), headers={"Content-Type": "application/json"}, timeout=30)
        return r.status_code in (200, 202)
    except Exception:
        return False


def send_error_to_teams(error_message):
    """파이프라인 오류 발생 시 Teams에 알림을 보냅니다."""
    if not TEAMS_WEBHOOK_URL:
        return False

    today = datetime.now().strftime("%Y-%m-%d %H:%M")
    card = {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": [
                        {
                            "type": "TextBlock",
                            "size": "Large",
                            "weight": "Bolder",
                            "text": f"[오류] 키워드 자동화 실패 ({today})",
                            "color": "Attention",
                        },
                        {
                            "type": "TextBlock",
                            "text": error_message[:500],
                            "wrap": True,
                        },
                    ],
                },
            }
        ],
    }

    try:
        requests.post(
            TEAMS_WEBHOOK_URL,
            data=json.dumps(card),
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
    except Exception:
        pass

    return True


def send_to_teams(analysis_results, copies=None):
    """분석 결과를 Teams 채널에 전송합니다."""
    if not TEAMS_WEBHOOK_URL:
        print("[Teams] TEAMS_WEBHOOK_URL이 설정되지 않았습니다. 전송을 건너뜁니다.")
        return False

    print("=" * 50)
    print("  Phase 5: Teams 알림 전송")
    print("=" * 50)

    card = _build_message(analysis_results, copies)

    try:
        response = requests.post(
            TEAMS_WEBHOOK_URL,
            data=json.dumps(card),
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
