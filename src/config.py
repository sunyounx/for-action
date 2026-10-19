import json
import os
import re
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _sanitize_brand_id(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return "default"
    return re.sub(r"[^a-zA-Z0-9_-]", "_", s)[:64]


def _brand_env_token(brand_id: str) -> str:
    """PIPELINE_BRANDS_JSON 의 id → .env 접두어 (대문자). 예: menokin → MENOKIN."""
    return (brand_id or "").strip().upper()


def _first_nonempty_env(*keys: str) -> str:
    for k in keys:
        v = (os.getenv(k) or "").strip()
        if v:
            return v
    return ""


def _merge_brand_teams_from_env(brand: dict) -> dict:
    """JSON에 비어 있는 팀즈·딥링크만 .env 브랜드별 변수로 채웁니다.

    브랜드 id가 `menokin`이면 (대소문자 무관, sanitize 후 대문자 토큰):
      - MENOKIN_TEAMS_WEBHOOK_URL 또는 MENOKIN_WEBHOOK_URL
      - MENOKIN_TEAMS_WEBHOOK_URL_NOTIFY 또는 MENOKIN_WEBHOOK_URL_NOTIFY
      - MENOKIN_LABS_DEEP_LINK 또는 MENOKIN_DEEP_LINK 또는 MENOKIN_TEAMS_DEEP_LINK

    `older` → OLDER_* 동일 규칙.
    JSON 필드가 이미 있으면 그대로 우선(비어 있을 때만 .env 사용).
    모두 없으면 전역 TEAMS_WEBHOOK_URL / TEAMS_WEBHOOK_URL_NOTIFY / LABS_DEEP_LINK (notifier·main 폴백).
    """
    token = _brand_env_token(brand["id"])
    tw = (brand.get("teams_webhook_url") or "").strip()
    twn = (brand.get("teams_webhook_url_notify") or "").strip()
    dl = (brand.get("deep_link") or "").strip()

    if not tw:
        tw = _first_nonempty_env(
            f"{token}_TEAMS_WEBHOOK_URL",
            f"{token}_WEBHOOK_URL",
        )
    if not twn:
        twn = _first_nonempty_env(
            f"{token}_TEAMS_WEBHOOK_URL_NOTIFY",
            f"{token}_WEBHOOK_URL_NOTIFY",
        )
    if not dl:
        dl = _first_nonempty_env(
            f"{token}_LABS_DEEP_LINK",
            f"{token}_DEEP_LINK",
            f"{token}_TEAMS_DEEP_LINK",
        )

    return {
        **brand,
        "teams_webhook_url": tw,
        "teams_webhook_url_notify": twn,
        "deep_link": dl,
    }


def _parse_brand_date_offset(raw) -> int:
    """브랜드 JSON date_offset: 1 이상 정수, 잘못된 값·생략 시 1."""
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return 1
    return v if v >= 1 else 1


def load_pipeline_brands():
    """멀티 브랜드 파이프라인 설정. 비어 있으면 단일 브랜드(.env 기본값만 사용).

    환경변수 PIPELINE_BRANDS_JSON 예 (한 줄 JSON):
    [
      {"id":"older","name":"올더뮤","google_sheets_url":"https://docs.google.com/...",
       "google_sheets_worksheet":"시트1","instagram_targets":"acc1,acc2",
       "teams_webhook_url":"https://outlook.office.com/webhook/...",
       "teams_webhook_url_notify":"...",
       "deep_link":"https://teams.microsoft.com/l/channel/..."},
      {"id":"menokin","name":"메노킨",...}
    ]

    Teams 웹훅·딥링크는 JSON에 넣지 않고 .env 만 써도 됩니다 (id 대문자 접두어):
      OLDER_WEBHOOK_URL, OLDER_WEBHOOK_URL_NOTIFY, OLDER_LABS_DEEP_LINK,
      MENOKIN_WEBHOOK_URL, MENOKIN_WEBHOOK_URL_NOTIFY, MENOKIN_LABS_DEEP_LINK
    (또는 TEAMS_WEBHOOK_URL 이 포함된 이름 — _merge_brand_teams_from_env 참고)

    JSON에 값이 있으면 JSON 우선, 비어 있으면 위 브랜드별 ENV → 그다음 전역 TEAMS_* / LABS_DEEP_LINK.
    instagram_targets 생략·빈 문자열이면 해당 브랜드 인스타 단계는 건너뜀.
    sheets_auth: 생략 시 data_loader 가 GOOGLE_OAUTH_REFRESH_TOKEN 유무로 OAuth/서비스 계정 자동 선택.
      "oauth" 는 OAuth 강제, "service_account" 는 서비스 계정 강제.
    date_offset: (선택) 기본 1. --date/--yesterday/--today-only 미지정 시 KST 기준 N일 전 리뷰만 분석.
    expressions_to_chat: (선택) true 이면 인상적 표현만 서브 웹훅으로 별도 카드(notifier).
    chat_webhook_url: (선택) teams_webhook_url(채널방)에 보내는 모든 카드(리뷰 리포트·인스타·통합 카드,
      expressions_to_chat 표현 카드)를 이 웹훅(채팅방)에도 보낸다. 없으면 expressions_webhook_url을
      채팅방으로 쓴다. --no-chat 실행 시 생략.
    """
    raw = os.getenv("PIPELINE_BRANDS_JSON", "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        bid = _sanitize_brand_id(str(item.get("id", "") or item.get("slug", "") or ""))
        name = (item.get("name") or item.get("label") or bid).strip()
        url = (item.get("google_sheets_url") or "").strip()
        ig = (item.get("instagram_targets") or "").strip()
        # 시트 URL이 없어도 instagram_targets 가 있으면 '인스타 단독' 브랜드로 허용.
        # 둘 다 없으면 의미 없는 브랜드이므로 스킵.
        if not url and not ig:
            continue
        ws = (item.get("google_sheets_worksheet") or "").strip()
        tw = (item.get("teams_webhook_url") or "").strip()
        twn = (item.get("teams_webhook_url_notify") or "").strip()
        dl = (
            (item.get("deep_link") or item.get("teams_deep_link") or item.get("labs_deep_link") or "")
            .strip()
        )
        sheets_auth = (item.get("sheets_auth") or "").strip()
        date_offset = _parse_brand_date_offset(item.get("date_offset", 1))
        expressions_to_chat = bool(item.get("expressions_to_chat"))
        review_expressions_in_instagram = bool(item.get("review_expressions_in_instagram"))
        expressions_webhook_url = (item.get("expressions_webhook_url") or "").strip()
        disable_notify_card = bool(item.get("disable_notify_card"))
        chat_webhook_url = (item.get("chat_webhook_url") or "").strip()
        out.append(
            _merge_brand_teams_from_env(
                {
                    "id": bid,
                    "name": name or bid,
                    "google_sheets_url": url,
                    "google_sheets_worksheet": ws,
                    "instagram_targets": ig,
                    "teams_webhook_url": tw,
                    "teams_webhook_url_notify": twn,
                    "deep_link": dl,
                    "sheets_auth": sheets_auth,
                    "date_offset": date_offset,
                    "expressions_to_chat": expressions_to_chat,
                    "review_expressions_in_instagram": review_expressions_in_instagram,
                    "expressions_webhook_url": expressions_webhook_url,
                    "disable_notify_card": disable_notify_card,
                    "chat_webhook_url": chat_webhook_url,
                }
            )
        )
    return out


PIPELINE_BRANDS = load_pipeline_brands()

GOOGLE_SHEETS_URL = os.getenv("GOOGLE_SHEETS_URL", "")
GOOGLE_SHEETS_WORKSHEET = os.getenv("GOOGLE_SHEETS_WORKSHEET", "")
GOOGLE_CREDENTIALS_PATH = os.getenv("GOOGLE_CREDENTIALS_PATH", "credentials/service_account.json")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
TEAMS_WEBHOOK_URL = os.getenv("TEAMS_WEBHOOK_URL", "")
TEAMS_WEBHOOK_URL_NOTIFY = os.getenv("TEAMS_WEBHOOK_URL_NOTIFY", "").strip()
# Teams 채널 딥링크 (Adaptive Card Action.OpenUrl)
LABS_DEEP_LINK = os.getenv("LABS_DEEP_LINK", "").strip()

# 에러 알림 전용 채널(버그방). ERROR_WEBHOOK_URL 설정 시 모든 오류 알림이 이 웹훅으로만 감.
# 미설정 시 기존처럼 브랜드/전역 웹훅으로 폴백. ERROR_DEEP_LINK는 오류 카드의 '채널 이동' 버튼.
ERROR_WEBHOOK_URL = os.getenv("ERROR_WEBHOOK_URL", "").strip()
ERROR_DEEP_LINK = os.getenv("ERROR_DEEP_LINK", "").strip()

# Safety: disable all Teams webhooks (send_* functions will no-op)
DISABLE_TEAMS_SEND = (os.getenv("DISABLE_TEAMS_SEND", "") or "").strip().lower() in ("1", "true", "yes", "y", "on")

# FFmpeg (pydub용, PATH에 없을 때)
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "").strip()

# Instagram (Business Discovery)
# 토큰은 런타임(token_refresh)에 갱신되므로 모듈 상수로 스냅샷하지 않습니다.
# 반드시 get_instagram_token()으로 호출 시점에 읽으세요.


def get_instagram_token() -> str:
    return (os.getenv("INSTAGRAM_ACCESS_TOKEN", "") or "").strip()


INSTAGRAM_USER_ID = os.getenv("INSTAGRAM_USER_ID", "").strip()
INSTAGRAM_TARGETS = [t.strip() for t in os.getenv("INSTAGRAM_TARGETS", "").split(",") if t.strip()]
# VIDEO 텍스트: transcript | ocr | both(둘 다) | gemini(1회 API 전사+OCR, 가장 빠름)
INSTAGRAM_VIDEO_MODE = (os.getenv("INSTAGRAM_VIDEO_MODE", "both") or "both").strip().lower()

# OAuth (사용자 기반) - refresh_token 기반 자동 갱신
GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
GOOGLE_OAUTH_REFRESH_TOKEN = os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN", "").strip()
GOOGLE_OAUTH_TOKEN_URI = os.getenv("GOOGLE_OAUTH_TOKEN_URI", "https://oauth2.googleapis.com/token").strip()

# OAuth 갱신 시 스코프는 refresh_token 발급 때 동의한 것과 맞아야 함(불일치 시 invalid_scope).
# 비우면 빈 리스트 → data_loader 에서 scopes=None 으로 넘겨 refresh 요청에 scope 파라미터 생략(동의 스코프 유지).
def _parse_google_oauth_scopes() -> list[str]:
    raw = (os.getenv("GOOGLE_OAUTH_SCOPES", "") or "").strip()
    if raw:
        return [s.strip() for s in raw.split(",") if s.strip()]
    return []


GOOGLE_OAUTH_SCOPES = _parse_google_oauth_scopes()

# Corpus max docs (cutoff oldest by collected_at)
def _env_int(name: str, default: int) -> int:
    try:
        v = str(os.getenv(name, "")).strip()
        return int(v) if v else default
    except Exception:
        return default


INSTAGRAM_IDF_MAX_DOCS = _env_int("INSTAGRAM_IDF_MAX_DOCS", 200_000)
REVIEWS_CORPUS_MAX_DOCS = _env_int("REVIEWS_CORPUS_MAX_DOCS", 200_000)

SAMPLE_CSV_PATH = BASE_DIR / "sample.csv"

REQUIRED_COLUMNS = [
    "acnt_nm",
    "date",
    "id",
    "created_at",
    "review_id",
    "image",
    "video",
    "product_code",
    "product_id",
    "content",
    "product",
    "order_item",
    "product_name",
    "product_option",
    "product_url",
    "user_id",
    "user_name",
    "감정 분석",
]

OUTPUT_DIR = BASE_DIR / "output"
OUTPUT_DIR.mkdir(exist_ok=True)


def validate_env():
    """필수 환경변수 누락 시 명확한 에러 메시지를 출력합니다."""
    missing = []
    if not GOOGLE_SHEETS_URL and not PIPELINE_BRANDS:
        missing.append("GOOGLE_SHEETS_URL (또는 PIPELINE_BRANDS_JSON)")
    if not GEMINI_API_KEY:
        missing.append("GEMINI_API_KEY")

    cred_path = BASE_DIR / GOOGLE_CREDENTIALS_PATH
    if not cred_path.exists():
        missing.append(f"GOOGLE_CREDENTIALS_PATH (파일 없음: {cred_path})")

    if missing:
        raise EnvironmentError(
            f"필수 환경변수/파일이 누락되었습니다:\n"
            + "\n".join(f"  - {m}" for m in missing)
            + "\n\n.env 파일과 credentials 폴더를 확인해주세요."
        )
