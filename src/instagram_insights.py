"""Instagram 인사이트 - TF-IDF 키워드 + 주목할 만한 영상."""

import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import google.generativeai as genai
import pandas as pd

from src.config import BASE_DIR, GEMINI_API_KEY, FFMPEG_PATH, INSTAGRAM_VIDEO_MODE
from src.copy_persona import INSIGHT_LEGAL_GUIDE
from src.instagram_keywords import compute_tfidf_keywords
from src.subtitle_extractor import extract_subtitles_from_video, extract_text_from_image

genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel("gemini-2.5-flash")

# pydub ffmpeg 경로
def _setup_ffmpeg_path():
    import os
    candidates = [
        FFMPEG_PATH,
        r"C:\ffmpeg\bin",
        r"C:\tools\ffmpeg\bin",
        Path.home() / "ffmpeg" / "bin",
        Path.home() / "Downloads" / "ffmpeg-8.1-essentials_build" / "bin",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        p = Path(candidate) if isinstance(candidate, str) else candidate
        if (p / "ffmpeg.exe").exists():
            os.environ["PATH"] = str(p.resolve()) + os.pathsep + os.environ.get("PATH", "")
            break

_setup_ffmpeg_path()

DATA_DIR = BASE_DIR / "data"

TRANSCRIPT_PROMPT = """아래 오디오의 내용을 문자 그대로 전사(transcription)해주세요.
말하는 내용을 빠짐없이 텍스트로 옮겨주세요. 음성만 전사하고, 추가 설명은 하지 마세요."""

NOTABLE_POSTS_PROMPT = """올더뮤 뮤신(일반식품) 퍼포먼스 마케터 관점에서, 아래 인스타그램 게시물 중 주목할 만한 3~5개를 골라주세요.
""" + INSIGHT_LEGAL_GUIDE + """
각 게시물에 대해:
1. permalink (URL)
2. 주목할 만한 이유 (1~2문장, 퍼포먼스 마케팅 활용 가치)

형식:
- [URL] 이유
- [URL] 이유
...

식품법 위반 소지(기능성·효능 직접 표현)가 있는 게시물은 제외하세요.

---
게시물 목록:
{posts_text}
---
"""


def _call_gemini(contents, label="Gemini"):
    for attempt in range(3):
        try:
            response = model.generate_content(contents)
            return response.text.strip() if response.text else None
        except Exception as e:
            err_str = str(e)
            if "quota" in err_str.lower() or "billing" in err_str.lower():
                print(f"  [{label}] API 쿼터 초과 - 건너뜁니다.")
                return None
            if "429" in err_str and attempt < 2:
                wait = 10 * (attempt + 1)
                print(f"  [{label}] Rate Limit - {wait}초 대기... ({attempt + 1}/3)")
                time.sleep(wait)
            else:
                print(f"  [{label}] 오류: {err_str.split(chr(10))[0][:100]}")
                return None
    return None


def extract_audio_from_video(video_path: Path) -> Path | None:
    try:
        from pydub import AudioSegment
        audio = AudioSegment.from_file(str(video_path))
        out_path = Path(tempfile.gettempdir()) / f"{video_path.stem}_audio.mp3"
        audio.export(str(out_path), format="mp3")
        return out_path
    except Exception as e:
        print(f"  [오디오 추출] 실패: {e}")
        return None


def get_audio_transcript(audio_path: Path) -> str | None:
    try:
        uploaded = genai.upload_file(str(audio_path), mime_type="audio/mpeg")
        return _call_gemini([uploaded, TRANSCRIPT_PROMPT], label="Gemini Audio 전사")
    except Exception as e:
        print(f"  [Gemini Audio 전사] 오류: {e}")
        return None


def extract_content_text_for_post(row: dict, data_dir: Path) -> str:
    """게시물 1건에서 텍스트 추출 (캡션 + 전사 + OCR)."""
    parts = []
    caption = str(row.get("caption", "") or "").strip()
    if caption:
        parts.append(caption)

    local_path = row.get("local_path", "")
    media_type = str(row.get("media_type", "")).upper()
    full_path = data_dir / local_path if local_path else None

    if full_path and full_path.exists():
        if media_type == "VIDEO":
            use_transcript = INSTAGRAM_VIDEO_MODE in ("transcript", "both")
            use_ocr = INSTAGRAM_VIDEO_MODE in ("ocr", "both")
            if use_transcript:
                transcript = ""
                audio_path = extract_audio_from_video(full_path)
                if audio_path:
                    transcript = get_audio_transcript(audio_path) or ""
                    if audio_path.exists():
                        try:
                            audio_path.unlink()
                        except Exception:
                            pass
                if transcript:
                    parts.append(transcript.strip())
            if use_ocr:
                subtitles = extract_subtitles_from_video(full_path, fps=0.5)
                if subtitles:
                    parts.append(subtitles.strip())
        elif media_type == "IMAGE":
            ocr_text = extract_text_from_image(full_path)
            if ocr_text:
                parts.append(ocr_text.strip())

    return "\n".join(parts).strip()


def extract_content_for_all_posts(posts_df: pd.DataFrame, max_workers: int = 3) -> pd.DataFrame:
    """모든 게시물에 content_text 추출 (병렬). max_workers: Gemini rate limit 고려해 2~3 권장."""
    df = posts_df.copy()
    rows = [row.to_dict() for _, row in df.iterrows()]
    texts = [None] * len(rows)
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(extract_content_text_for_post, r, DATA_DIR): i for i, r in enumerate(rows)}
        for f in as_completed(futures):
            i = futures[f]
            texts[i] = f.result()
    df["content_text"] = texts
    return df


def pick_notable_posts(posts_df: pd.DataFrame, top_n: int = 5) -> pd.DataFrame:
    """Gemini으로 주목할 만한 게시물 3~5개 추출 (permalink + 이유)."""
    if posts_df.empty or len(posts_df) < 2:
        return pd.DataFrame()

    lines = []
    for _, row in posts_df.iterrows():
        account = row.get("account", "")
        permalink = row.get("permalink", "")
        caption = str(row.get("caption", "") or "")[:80]
        like_count = row.get("like_count", 0)
        comments_count = row.get("comments_count", 0)
        media_type = row.get("media_type", "")
        content = str(row.get("content_text", "") or "")[:200]
        lines.append(f"- [{permalink}] @{account} | {media_type} | ♥{like_count} 💬{comments_count}\n  캡션: {caption}\n  내용: {content}")

    posts_text = "\n\n".join(lines)
    prompt = NOTABLE_POSTS_PROMPT.format(posts_text=posts_text[:6000])
    result = _call_gemini(prompt, label="주목 영상 선정")
    if not result:
        return pd.DataFrame()

    # 파싱: - [URL] 이유
    permalink_to_reason = {}
    for line in result.strip().split("\n"):
        line = line.strip()
        if not line or not line.startswith("-"):
            continue
        m = re.search(r"\[(https?://[^\]]+)\]\s*(.+)", line)
        if m:
            url, reason = m.group(1), m.group(2).strip()
            permalink_to_reason[url] = reason

    if not permalink_to_reason:
        return pd.DataFrame()

    # permalink로 매칭
    matched = []
    for _, row in posts_df.iterrows():
        url = str(row.get("permalink", "") or "").strip()
        if url in permalink_to_reason:
            matched.append({
                **row.to_dict(),
                "reason": permalink_to_reason[url],
            })
            if len(matched) >= top_n:
                break

    return pd.DataFrame(matched)


def build_insights(posts_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """TF-IDF 키워드 + 주목할 만한 영상 생성.

    Returns:
        (keywords_df, notable_df)
    """
    if posts_df.empty:
        return pd.DataFrame(), pd.DataFrame(), {}

    print("  [1/3] 텍스트 추출 중...")
    df_with_content = extract_content_for_all_posts(posts_df)
    has_content = df_with_content["content_text"].str.len().fillna(0) > 0
    if not has_content.any():
        print("  [경고] 추출된 텍스트 없음.")
        return pd.DataFrame(), pd.DataFrame(), {}

    print("  [2/3] TF-IDF 키워드 계산 중...")
    keywords_df, keywords_per_post = compute_tfidf_keywords(df_with_content, top_n=20)
    if not keywords_df.empty:
        print(f"  트렌드 키워드 {len(keywords_df)}개")

    print("  [3/3] 주목할 만한 영상 선정 중...")
    notable_df = pick_notable_posts(df_with_content, top_n=5)
    if not notable_df.empty:
        print(f"  주목 영상 {len(notable_df)}건")

    return keywords_df, notable_df, keywords_per_post


# 하위 호환: 기존 run_instagram_daily에서 사용
def extract_insights_for_posts(posts_df: pd.DataFrame) -> dict:
    """신규: keywords_df + notable_df + keywords_per_post 반환."""
    keywords_df, notable_df, keywords_per_post = build_insights(posts_df)
    return {"keywords": keywords_df, "notable": notable_df, "keywords_per_post": keywords_per_post}


def pick_top_for_teams(
    daily_df: pd.DataFrame,
    insights: dict,
    top_n: int = 5,
) -> pd.DataFrame:
    """주목할 만한 영상 DataFrame 반환 (notable이 있으면 그대로, 없으면 engagement 상위)."""
    notable = insights.get("notable")
    if notable is not None and isinstance(notable, pd.DataFrame) and not notable.empty:
        return notable.head(top_n).reset_index(drop=True)
    # fallback: engagement 상위
    if daily_df.empty:
        return pd.DataFrame()
    daily_df = daily_df.copy()
    daily_df["_eng"] = daily_df["like_count"].fillna(0).astype(int) + daily_df["comments_count"].fillna(0).astype(int)
    return daily_df.nlargest(top_n, "_eng").drop(columns=["_eng"], errors="ignore").reset_index(drop=True)
