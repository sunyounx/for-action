#!/usr/bin/env python3
"""send_simple_notify()만 단독 테스트 (TEAMS_WEBHOOK_URL_NOTIFY 또는 --url).

페이로드에 LABS_DEEP_LINK 기반 '해당 채널로 이동' 버튼(Action.OpenUrl) 포함 여부를 검수합니다.

Usage:
  python scripts/test_send_simple_notify.py
  python scripts/test_send_simple_notify.py --message "테스트"
  python scripts/test_send_simple_notify.py --url "https://..."
  python scripts/test_send_simple_notify.py --dry-run          # 전송 없이 페이로드 검수만
  python scripts/test_send_simple_notify.py --require-labs-link # LABS_DEEP_LINK 필수
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 프로젝트 루트에서 실행되도록
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import LABS_DEEP_LINK  # noqa: E402
from src.notifier import build_simple_notify_payload, send_simple_notify  # noqa: E402


def _audit_channel_button(payload: dict, expected_link: str) -> tuple[bool, list[str]]:
    """Adaptive Card에 Action.OpenUrl(채널 링크)이 기대와 일치하는지 검사."""
    lines: list[str] = []
    inner = (payload.get("attachments") or [{}])[0].get("content") or {}
    actions = inner.get("actions") or []
    open_urls = [a for a in actions if a.get("type") == "Action.OpenUrl"]

    if not expected_link:
        lines.append("[검수] LABS_DEEP_LINK 미설정 → 카드에 채널 버튼이 붙지 않습니다.")
        if open_urls:
            lines.append(f"  (경고) 그런데 actions에 OpenUrl이 {len(open_urls)}개 있음 — 설정/코드 불일치 가능")
            return False, lines
        return True, lines

    lines.append(f"[검수] LABS_DEEP_LINK 설정됨 (길이 {len(expected_link)}자)")
    if not open_urls:
        lines.append("[검수 실패] Action.OpenUrl 액션이 없습니다. 버튼이 전송되지 않습니다.")
        return False, lines
    first = open_urls[0]
    url = (first.get("url") or "").strip()
    title = first.get("title", "")
    if url != expected_link:
        lines.append(f"[검수 실패] URL 불일치.")
        lines.append(f"  기대: {expected_link!r}")
        lines.append(f"  실제: {url!r}")
        return False, lines
    lines.append(f"[검수 OK] 채널 이동 버튼 포함: title={title!r}, url 일치")
    return True, lines


def main() -> None:
    parser = argparse.ArgumentParser(description="send_simple_notify 단독 테스트 + 채널 버튼 검수")
    parser.add_argument(
        "--message",
        "-m",
        default="send_simple_notify 단독 테스트 (채널 버튼 검수)",
        help="보낼 텍스트",
    )
    parser.add_argument(
        "--url",
        default="",
        help="웹훅 URL (미지정 시 .env의 TEAMS_WEBHOOK_URL_NOTIFY 사용)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Teams로 전송하지 않고 페이로드 검수만 합니다.",
    )
    parser.add_argument(
        "--deep-link",
        default="",
        help="검수 시 기대하는 채널 URL (미지정 시 .env LABS_DEEP_LINK와 동일하게 검사).",
    )
    parser.add_argument(
        "--require-labs-link",
        action="store_true",
        help=".env에 LABS_DEEP_LINK가 없으면 종료 코드 1 (버튼 테스트용).",
    )
    parser.add_argument(
        "--show-json",
        action="store_true",
        help="검수 후 adaptive content JSON 일부를 출력합니다.",
    )
    args = parser.parse_args()

    expected = (args.deep_link or "").strip() or (LABS_DEEP_LINK or "").strip()
    if args.require_labs_link and not (LABS_DEEP_LINK or "").strip():
        print("[FAIL] --require-labs-link 인데 LABS_DEEP_LINK가 비어 있습니다.")
        sys.exit(1)

    explicit_dl = (args.deep_link or "").strip() or None
    payload = build_simple_notify_payload(args.message, deep_link=explicit_dl)
    audit_ok, audit_lines = _audit_channel_button(payload, expected)
    for line in audit_lines:
        print(line)

    if args.show_json:
        inner = (payload.get("attachments") or [{}])[0].get("content") or {}
        print("[페이로드] adaptive content:")
        print(json.dumps(inner, ensure_ascii=False, indent=2))

    if not audit_ok:
        print("[FAIL] 채널 버튼 페이로드 검수 실패 (위 메시지 참고)")
        sys.exit(1)

    if args.dry_run:
        print("[OK] dry-run: 전송 생략, 페이로드 검수 통과")
        sys.exit(0)

    url = (args.url or "").strip() or None
    ok = send_simple_notify(args.message, webhook_url=url, deep_link=explicit_dl)
    if ok:
        print("[OK] send_simple_notify HTTP 성공 (200/202) — Teams에서 버튼 노출 여부 확인")
        sys.exit(0)
    print("[FAIL] send_simple_notify 실패 또는 TEAMS_WEBHOOK_URL_NOTIFY 미설정 / 요청 오류")
    sys.exit(1)


if __name__ == "__main__":
    main()
