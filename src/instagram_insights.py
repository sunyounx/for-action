"""Instagram 게시물 인사이트 추출 - Gemini Vision(이미지) / Gemini Audio(영상)."""

import re
import tempfile
import time
from pathlib import Path

import google.generativeai as genai
import pandas as pd

from src.config import BASE_DIR, GEMINI_API_KEY, FFMPEG_PATH

genai.configure(api_key=GEMINI_API_KEY)

# pydub가 ffmpeg를 찾지 못할 때 .env의 FFMPEG_PATH 또는 기본 경로 사용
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
model = genai.GenerativeModel("gemini-2.5-flash")

DATA_DIR = BASE_DIR / "data"
INSTA_MEDIA_DIR = DATA_DIR / "insta_media"

SUMMARY_PROMPT = """뷰티/건강기능식품 퍼포먼스 마케터가 인상적이고 독특한 광고 카피를 발굴하는 관점에서 아래 인스타그램 콘텐츠를 분석해주세요.
캡션: {caption}

1~2문장으로 핵심만 요약: 뷰티/건강기능식품 광고 카피로 활용할 수 있는 인상적이고 독특한 핵심 메시지 또는 소비자 설득 포인트."""

BEST_INSIGHTS_PROMPT = """아래는 인스타그램 게시물 인사이트입니다. 뷰티/건강기능식품 퍼포먼스 마케터가 카피 발굴 시 인상적이고 독특한 표현을 활용할 수 있는 가치가 높은 순서대로 최대 3개의 media_id를 골라주세요.
중요: 계정당 최대 1개만. (같은 계정이 여러 개 있으면 그중 가장 가치 높은 1개만)
형식: 한 줄에 media_id 하나씩 (숫자만), 가치 높은 순서.

---
{insights_text}
"""


def _call_gemini(contents, label="Gemini"):
    """Gemini API 호출 (파일+프롬프트 또는 텍스트만)."""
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
    """영상에서 오디오 추출 (pydub + ffmpeg)."""
    try:
        from pydub import AudioSegment
        audio = AudioSegment.from_file(str(video_path))
        out_path = Path(tempfile.gettempdir()) / f"{video_path.stem}_audio.mp3"
        audio.export(str(out_path), format="mp3")
        return out_path
    except Exception as e:
        print(f"  [오디오 추출] 실패: {e}")
        return None


def summarize_media_audio(audio_path: Path, caption: str) -> str | None:
    """오디오 → Gemini 요약."""
    try:
        uploaded = genai.upload_file(str(audio_path), mime_type="audio/mpeg")
        prompt = SUMMARY_PROMPT.format(caption=caption or "(없음)")
        return _call_gemini([uploaded, prompt], label="Gemini Audio")
    except Exception as e:
        print(f"  [Gemini Audio] 오류: {e}")
        return None


def summarize_media_image(image_path: Path, caption: str) -> str | None:
    """이미지 → Gemini Vision 요약."""
    try:
        uploaded = genai.upload_file(str(image_path))
        prompt = SUMMARY_PROMPT.format(caption=caption or "(없음)")
        return _call_gemini([uploaded, prompt], label="Gemini Vision")
    except Exception as e:
        print(f"  [Gemini Vision] 오류: {e}")
        return None


def extract_insights_for_posts(posts_df: pd.DataFrame) -> dict[str, str]:
    """게시물별 인사이트 추출. media_id → insight 매핑."""
    insights = {}
    for _, row in posts_df.iterrows():
        media_id = str(row.get("media_id", ""))
        media_type = str(row.get("media_type", "")).upper()
        local_path = row.get("local_path", "")
        caption = str(row.get("caption", "") or "")

        if not local_path:
            continue

        full_path = DATA_DIR / local_path
        if not full_path.exists():
            continue

        if media_type == "VIDEO":
            audio_path = extract_audio_from_video(full_path)
            if audio_path:
                summary = summarize_media_audio(audio_path, caption)
                if audio_path.exists():
                    try:
                        audio_path.unlink()
                    except Exception:
                        pass
                if summary:
                    insights[media_id] = summary
        elif media_type == "IMAGE":
            summary = summarize_media_image(full_path, caption)
            if summary:
                insights[media_id] = summary

    return insights


def pick_best_insights(insights: dict[str, str], top_n: int = 3) -> list[str]:
    """인사이트 목록 중 마케팅 가치 높은 순서로 최대 top_n개 media_id 반환 (Gemini 방법 A)."""
    if not insights:
        return []

    lines = []
    for mid, text in insights.items():
        lines.append(f"[{mid}]\n{text}")
    insights_text = "\n\n---\n\n".join(lines)

    prompt = BEST_INSIGHTS_PROMPT.format(insights_text=insights_text)
    result = _call_gemini(prompt, label="Gemini Best")
    if not result:
        return []

    # media_id 추출 (순서 유지, 중복 제거)
    selected = []
    seen = set()
    for line in result.strip().split("\n"):
        nums = re.findall(r"\d+", line.strip())
        for num in nums:
            if num in insights and num not in seen:
                selected.append(num)
                seen.add(num)
                break
            for m in insights:
                if m not in seen and (num == m or num in m):
                    selected.append(m)
                    seen.add(m)
                    break
            else:
                continue
            break
        if len(selected) >= top_n:
            break

    return selected[:top_n]


def pick_top_for_teams(
    daily_df: pd.DataFrame,
    insights: dict[str, str],
    top_n: int = 3,
) -> pd.DataFrame:
    """전부 처리 후 Gemini가 마케팅 가치 높은 순으로 top_n개 선정 → Teams 전송용 DataFrame."""
    if daily_df.empty or not insights:
        return pd.DataFrame()

    selected_ids = pick_best_insights(insights, top_n=6)
    if not selected_ids:
        return pd.DataFrame()

    result = daily_df[daily_df["media_id"].astype(str).isin(selected_ids)].copy()
    # Gemini 선정 순서 유지
    order = {mid: i for i, mid in enumerate(selected_ids)}
    result["_order"] = result["media_id"].astype(str).map(order)
    result = result.sort_values("_order").drop(columns=["_order"], errors="ignore")
    # 계정당 최대 1개, 전체 최대 top_n개
    seen_accounts = set()
    keep = []
    for _, row in result.iterrows():
        acc = row.get("account", "")
        if acc not in seen_accounts and len(keep) < top_n:
            seen_accounts.add(acc)
            keep.append(row)
    return pd.DataFrame(keep).reset_index(drop=True)
