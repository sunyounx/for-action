import json
from datetime import datetime

import pandas as pd
import requests

from src.config import TEAMS_WEBHOOK_URL


def _build_message(analysis_results, copies=None):
    """분석 결과를 Teams Adaptive Card 형식으로 구성합니다."""
    today = datetime.now().strftime("%Y-%m-%d")

    body = [
        {
            "type": "TextBlock",
            "size": "Large",
            "weight": "Bolder",
            "text": f"키워드 & 카피 인사이트 리포트 ({today})",
        },
    ]

    # TF-IDF 핵심 키워드
    if "tfidf" in analysis_results:
        top5 = analysis_results["tfidf"].head(5)
        tfidf_text = " / ".join(
            f"**{row['keyword']}**({row['tfidf_score']:.3f})"
            for _, row in top5.iterrows()
        )
        body.append({
            "type": "TextBlock",
            "text": f"**TF-IDF 핵심 키워드:** {tfidf_text}",
            "wrap": True,
        })

    # 테마별 특별한 표현 (n-gram)
    if "smart_phrases" in analysis_results and isinstance(analysis_results["smart_phrases"], pd.DataFrame) and len(analysis_results["smart_phrases"]) > 0:
        df = analysis_results["smart_phrases"]
        theme_text = ""
        for theme in df["theme"].unique():
            subset = df[df["theme"] == theme]
            phrases = subset["phrase"].tolist()[:3]
            theme_text += f"\n\n**[{theme}]**\n\n"
            for p in phrases:
                theme_text += f"- {p}\n"
        body.append({
            "type": "TextBlock",
            "text": f"**테마별 특별한 표현**{theme_text}",
            "wrap": True,
        })

    # 감정별 표현 (소구점 / Pain Point)
    if "smart_sentiment_phrases" in analysis_results and analysis_results["smart_sentiment_phrases"]:
        sent_data = analysis_results["smart_sentiment_phrases"]
        for sentiment, themed in sent_data.items():
            if not themed:
                continue
            label = "소구점" if sentiment == "긍정" else ("Pain Point" if sentiment == "부정" else "중립 인사이트")
            sent_text = f"\n\n"
            for theme, items in themed.items():
                phrases = [item["phrase"] for item in items[:2]]
                sent_text += f"**[{theme}]** " + " / ".join(phrases) + "\n\n"
            body.append({
                "type": "TextBlock",
                "text": f"**{sentiment} 리뷰 {label}**{sent_text}",
                "wrap": True,
            })

    # AI 생성 카피
    if copies:
        copies_text = ""
        for persona, text in copies.items():
            if "[오류]" not in text:
                copies_text += f"\n\n**{persona}**\n\n{text}\n"
        if copies_text:
            body.append({
                "type": "TextBlock",
                "text": f"**AI 생성 카피**{copies_text}",
                "wrap": True,
            })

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
