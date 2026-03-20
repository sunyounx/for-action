import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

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
    if not GOOGLE_SHEETS_URL:
        missing.append("GOOGLE_SHEETS_URL")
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
