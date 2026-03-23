#!/usr/bin/env python3
"""브랜드 라우팅·stable review_id·페르소나 분기 스모크 (네트워크/Gemini 없음).

Usage (프로젝트 루트):
  python scripts/smoke_brand_routing.py
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.config import load_pipeline_brands  # noqa: E402  # 함수는 호출 시마다 os.environ 조회
from src.copy_persona import (  # noqa: E402
    build_notable_posts_prompt,
    copy_persona_prompt_for_brand,
    extract_legal_guide_for_brand,
)
from src.data_loader import normalize_review_sheet_columns  # noqa: E402
from src.notifier import build_simple_notify_payload  # noqa: E402


def _stable_like_row(r) -> str:
    key = "|".join(
        [
            str(r.get("product_id", "") or ""),
            str(r.get("content", "") or "")[:4000],
            str(r.get("date", "") or ""),
            str(r.get("product_name", "") or ""),
            str(r.get("감정 분석", "") or ""),
        ]
    ).encode("utf-8")
    return "rev_" + hashlib.sha256(key).hexdigest()[:32]


def main() -> int:
    # 1) PIPELINE_BRANDS에 deep_link 키가 로드되는지 (환경 미설정이면 스킵)
    brands = load_pipeline_brands()
    for b in brands:
        assert "deep_link" in b, "brand dict must include deep_link key"

    # 2) stable review_id
    df = pd.DataFrame(
        [
            {
                "product_id": "p1",
                "review": "좋아요",
                "Date_": "2026-01-01",
                "product_name": "X",
                "review_emotion": "긍정",
            }
        ]
    )
    out = normalize_review_sheet_columns(df)
    r0 = out.iloc[0]
    exp = _stable_like_row(r0)
    assert str(r0["review_id"]) == exp == str(r0["id"]), (r0["review_id"], exp)
    out2 = normalize_review_sheet_columns(df.copy())
    assert str(out2.iloc[0]["review_id"]) == exp, "same input → same id"

    # 3) 페르소나 분기
    assert "식품" in copy_persona_prompt_for_brand(None)
    assert "menokin" in copy_persona_prompt_for_brand("menokin").lower() or "메노킨" in copy_persona_prompt_for_brand(
        "menokin"
    )
    assert extract_legal_guide_for_brand("menokin") != extract_legal_guide_for_brand(None)

    # 4) 인스타 주목 영상 프롬프트 브랜드 분기
    p_old = build_notable_posts_prompt(None)
    p_men = build_notable_posts_prompt("menokin")
    assert "올더뮤" in p_old and "메노킨" in p_men

    # 5) NOTIFY 카드에 브랜드별 deep_link 주입
    pl = build_simple_notify_payload("x", deep_link="https://example.com/channel-a")
    inner = (pl.get("attachments") or [{}])[0].get("content") or {}
    actions = inner.get("actions") or []
    urls = [a.get("url") for a in actions if a.get("type") == "Action.OpenUrl"]
    assert urls and urls[0] == "https://example.com/channel-a", urls

    # 6) .env 스타일 브랜드별 웹훅·딥링크 (JSON에 팀즈 필드 없음)
    blob = json.dumps(
        [{"id": "menokin", "name": "메노킨", "google_sheets_url": "https://example.com/sheet1"}],
        ensure_ascii=False,
    )
    with patch.dict(
        os.environ,
        {
            "PIPELINE_BRANDS_JSON": blob,
            "MENOKIN_WEBHOOK_URL": "https://webhook.example/main",
            "MENOKIN_WEBHOOK_URL_NOTIFY": "https://webhook.example/notify",
            "MENOKIN_LABS_DEEP_LINK": "https://teams.example/channel",
        },
        clear=False,
    ):
        b2 = load_pipeline_brands()
        assert len(b2) == 1
        m = b2[0]
        assert m["teams_webhook_url"] == "https://webhook.example/main"
        assert m["teams_webhook_url_notify"] == "https://webhook.example/notify"
        assert m["deep_link"] == "https://teams.example/channel"

    print("[OK] smoke_brand_routing: brands schema, stable id, persona split, notify deep_link, env overlay")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
