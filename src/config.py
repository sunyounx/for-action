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


def load_pipeline_brands():
    """멀티 브랜드 파이프라인 설정. 비어 있으면 단일 브랜드(.env 기본값만 사용).

    환경변수 PIPELINE_BRANDS_JSON 예 (한 줄 JSON):
    [
      {"id":"older","name":"올더뮤","google_sheets_url":"https://docs.google.com/...",
       "google_sheets_worksheet":"시트1","instagram_targets":"acc1,acc2",
       "teams_webhook_url":"https://outlook.office.com/webhook/...",
       "teams_webhook_url_notify":"..."},
      {"id":"menokin","name":"메노킨",...}
    ]
    teams_* 생략 시 전역 TEAMS_WEBHOOK_URL / NOTIFY 사용.
    instagram_targets 생략·빈 문자열이면 해당 브랜드 인스타 단계는 건너뜀.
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
        if not url:
            continue
        ws = (item.get("google_sheets_worksheet") or "").strip()
        ig = (item.get("instagram_targets") or "").strip()
        tw = (item.get("teams_webhook_url") or "").strip()
        twn = (item.get("teams_webhook_url_notify") or "").strip()
        out.append(
            {
                "id": bid,
                "name": name or bid,
                "google_sheets_url": url,
                "google_sheets_worksheet": ws,
                "instagram_targets": ig,
                "teams_webhook_url": tw,
                "teams_webhook_url_notify": twn,
            }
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

# FFmpeg (pydub용, PATH에 없을 때)
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "").strip()

# Instagram (Business Discovery)
INSTAGRAM_ACCESS_TOKEN = os.getenv("INSTAGRAM_ACCESS_TOKEN", "").strip()
INSTAGRAM_USER_ID = os.getenv("INSTAGRAM_USER_ID", "").strip()
INSTAGRAM_TARGETS = [t.strip() for t in os.getenv("INSTAGRAM_TARGETS", "").split(",") if t.strip()]
# VIDEO 텍스트: transcript | ocr | both(둘 다) | gemini(1회 API 전사+OCR, 가장 빠름)
INSTAGRAM_VIDEO_MODE = (os.getenv("INSTAGRAM_VIDEO_MODE", "both") or "both").strip().lower()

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
