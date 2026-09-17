"""Instagram 인사이트 - TF-IDF 키워드 + 주목할 만한 영상."""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from src.config import BASE_DIR, GEMINI_API_KEY, FFMPEG_PATH, INSTAGRAM_VIDEO_MODE
from src.copy_persona import build_notable_posts_prompt
from src.instagram_keywords import compute_tfidf_keywords
from src.subtitle_extractor import extract_subtitles_from_video, extract_text_from_image

# Keep the parent process light.  In particular, do not import/configure the
# Gemini client or load an OCR model merely to process caption-only posts.
genai = None
model = None
model_fast = None
MEDIA_WORKER_MODULE = "src.instagram_media_worker"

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

VIDEO_TEXT_PROMPT = """이 영상에서 다음을 추출해 주세요:
1. 음성 전사: 말하는 내용을 문자 그대로 전사
2. 화면 텍스트: 자막, 그래픽, 오버레이 등 화면에 보이는 모든 텍스트

각각 구분해서 출력해 주세요. 형식:
[전사]
(음성 내용)

[화면 텍스트]
(화면에 보이는 텍스트들)
"""

TREND_EXPRESSIONS_PROMPT = """아래는 인스타그램 게시물에서 추출한 텍스트(캡션·전사·OCR)입니다.
이 중에서 **트렌드적인 어구**(지금 인스타에서 많이 쓰이거나 트렌드로 부상할 만한 문장 또는 구)를 최대 {top_n}개 골라주세요.
**제외 조건을 통과한 후보만** 최대 {top_n}개까지 선정해 주세요.
인상적인 표현보다 **트렌드·유행에 맞는 표현**에 집중해 주세요.
아래 텍스트는 당일·최근 게시물 위주로 수집된 것이므로, **최근 급부상한 뉘앙스**가 있는 어구를 우선합니다.

선정 기준 예:
- 해시태그/캡션에서 자주 보이는 패턴, 짧은 슬로건·멘트
- 제품·카테고리 트렌드와 맞는 어구
- 오래 반복되는 스테디셀러형 문구보다, **지난 약 1~2주 안에 급부상한 ‘라이징(Rising)’** 뉘앙스의 어구

### 제외 조건 (Negative constraints)
(실시간 웹 검색은 불가합니다. **일반 지식으로 판단할 때** 아래에 해당하면 후보에서 제외해 주세요.)

- 이미 **대중화·식상해진(Mainstreamed)** 트렌드나 밈(Meme)은 제외합니다.
- **출시·유행 시점이 오래된** 유행어, 챌린지, 틱톡/릴스 **오디오 템플릿**으로 널리 알려진 소재는 제외합니다. (가이드: 대략 **6개월 이상** 전부터 전 국민적으로 알려진 수준으로 보이는 것)
- **TV 뉴스나 대기업 광고에 이미 자주 등장할 정도로 고착**되어, “누구나 아는 소재” 수준인 것은 보고하지 마세요.
- 위에 해당하지 않더라도 **창의적·신선함이 없다고 느껴지는** 낡은 클리셰 표현은 넣지 마세요.

출력 형식 (반드시 이 형식을 지켜주세요):
1. 표현 | 선정이유
2. 표현 | 선정이유
...

---
텍스트 목록:
{text_block}
"""


def _get_gemini_model(fast: bool = False):
    """Lazily initialize Gemini in whichever process actually needs it."""
    global genai, model, model_fast
    if genai is None:
        import google.generativeai as _genai

        _genai.configure(api_key=GEMINI_API_KEY)
        genai = _genai
    if fast:
        if model_fast is None:
            model_fast = genai.GenerativeModel("gemini-2.5-flash")
        return model_fast
    if model is None:
        model = genai.GenerativeModel("gemini-2.5-flash")
    return model


def _call_gemini(contents, label="Gemini", use_model=None):
    target_model = use_model or _get_gemini_model()
    request_timeout = max(1.0, float(os.getenv("GEMINI_REQUEST_TIMEOUT_SEC", "90")))
    for attempt in range(3):
        try:
            # request_options is supported by google-generativeai and prevents
            # an HTTP call from turning a per-post timeout into an unbounded
            # wait.  Do not retry with an unbounded call if an old client
            # rejects the option.
            response = target_model.generate_content(
                contents, request_options={"timeout": request_timeout}
            )
            return response.text.strip() if response.text else None
        except TypeError as e:
            if "request_options" not in str(e):
                raise
            print(f"  [{label}] 요청 타임아웃 옵션을 지원하지 않는 클라이언트입니다.")
            return None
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


def _wait_gemini_file_active(uploaded, timeout_s: int = 60, poll_s: float = 2.0) -> bool:
    """업로드한 파일이 ACTIVE 상태가 될 때까지 대기합니다.

    google.generativeai upload_file 직후에는 파일이 PROCESSING 상태일 수 있어,
    바로 사용하면 'File is not in an ACTIVE state' 오류가 날 수 있습니다.
    """
    try:
        name = getattr(uploaded, "name", None)
        if not name:
            return True
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                f = genai.get_file(name)
                state = getattr(getattr(f, "state", None), "name", None) or str(getattr(f, "state", "") or "")
                if "ACTIVE" in state:
                    return True
                if "FAILED" in state:
                    return False
            except Exception:
                # get_file이 일시적으로 실패해도 계속 폴링
                pass
            time.sleep(poll_s)
        return False
    except Exception:
        return True


def get_audio_transcript(audio_path: Path) -> str | None:
    uploaded = None
    try:
        _get_gemini_model(fast=True)
        uploaded = genai.upload_file(str(audio_path), mime_type="audio/mpeg")
        if not _wait_gemini_file_active(uploaded, timeout_s=60, poll_s=2.0):
            print("  [Gemini Audio 전사] 파일이 ACTIVE 상태가 되지 않아 건너뜁니다.")
            return None
        return _call_gemini(
            [uploaded, TRANSCRIPT_PROMPT],
            label="Gemini Audio 전사",
            use_model=_get_gemini_model(fast=True),
        )
    except Exception as e:
        print(f"  [Gemini Audio 전사] 오류: {e}")
        return None
    finally:
        if uploaded:
            try:
                genai.delete_file(uploaded.name)
            except Exception:
                pass


def extract_video_text_via_gemini(video_path: Path) -> str | None:
    """비디오 1회 업로드 + 1회 API로 전사+OCR 통합 추출 (가장 빠름)."""
    if not video_path.exists():
        return None
    suffix = video_path.suffix.lower()
    mime_map = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
    mime_type = mime_map.get(suffix, "video/mp4")
    uploaded = None
    try:
        _get_gemini_model(fast=True)
        # google-generativeai's upload_file has no request_options parameter;
        # the surrounding disposable media worker supplies the hard deadline.
        uploaded = genai.upload_file(str(video_path), mime_type=mime_type)
        if not _wait_gemini_file_active(uploaded, timeout_s=120, poll_s=3.0):
            print("  [Gemini Video] 파일이 ACTIVE 상태가 되지 않아 건너뜁니다.")
            return None
        return _call_gemini(
            [uploaded, VIDEO_TEXT_PROMPT],
            label="Gemini Video 전사+OCR",
            use_model=_get_gemini_model(fast=True),
        )
    except Exception as e:
        print(f"  [Gemini Video] 오류: {e}")
        return None
    finally:
        if uploaded:
            try:
                genai.delete_file(uploaded.name)
            except Exception:
                pass


def extract_content_text_for_post(row: dict, data_dir: Path) -> str:
    """Backward-compatible one-post API using the hard process boundary."""
    text, _status, _detail = _extract_one_post_isolated(row, data_dir)
    return text


def _worker_timeout_seconds() -> float:
    """Per-media hard limit; deliberately conservative for VM memory safety."""
    try:
        return max(1.0, float(os.getenv("INSTAGRAM_TEXT_EXTRACT_TIMEOUT_SEC", "180")))
    except (TypeError, ValueError):
        return 180.0


def _worker_command(input_path: Path, output_path: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        MEDIA_WORKER_MODULE,
        "--input",
        str(input_path),
        "--output",
        str(output_path),
    ]


def _kill_process_tree(process: subprocess.Popen) -> None:
    """Kill a worker and all descendants without waiting on a stuck child."""
    if os.name == "posix":
        try:
            # Do not gate this on process.poll(): a worker can have exited
            # while an inherited stdout/stderr pipe remains open in ffmpeg.
            # Its dedicated process group still needs to be reaped.
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    else:  # pragma: no cover - exercised on Windows deployments
        if process.poll() is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        # Popen.wait() must not be allowed to turn a timed-out worker into a
        # second hang.  There is no useful result left to recover.
        pass
    try:
        process.communicate(timeout=1)
    except (subprocess.TimeoutExpired, OSError):
        for stream in (getattr(process, "stdout", None), getattr(process, "stderr", None)):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


def _run_media_worker(media_path: Path, media_type: str, timeout_s: float) -> tuple[str, str, str]:
    """Run one media extraction in a disposable process.

    Returns ``(text, status, detail)``.  The worker owns all OCR/Gemini model
    memory, so a timeout or native-library crash cannot poison the parent.
    """
    with tempfile.TemporaryDirectory(prefix="insta_extract_") as tmp:
        tmp_dir = Path(tmp)
        input_path = tmp_dir / "input.json"
        output_path = tmp_dir / "output.json"
        input_path.write_text(
            json.dumps({"media_path": str(media_path), "media_type": media_type}),
            encoding="utf-8",
        )
        kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "cwd": str(BASE_DIR),
        }
        if os.name == "posix":
            kwargs["start_new_session"] = True
        else:  # pragma: no cover - exercised on Windows deployments
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        process = None
        try:
            process = subprocess.Popen(_worker_command(input_path, output_path), **kwargs)
            try:
                process.communicate(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                _kill_process_tree(process)
                return "", "degraded_timeout", "worker timeout"
            if process.returncode != 0:
                # Never echo child output: it may contain an API error with a
                # token, URL, or media filename.  The status remains explicit.
                return "", "degraded_worker_error", f"worker exit {process.returncode}"
            try:
                result = json.loads(output_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return "", "degraded_worker_error", "invalid worker result"
            if not isinstance(result, dict) or result.get("ok") is not True:
                return "", "degraded_worker_error", "worker reported failure"
            text = str(result.get("text", "") or "").strip()
            if result.get("degraded") is True:
                return text, "degraded_worker_partial", "one extraction path failed"
            return text, "ok" if text else "ok_no_additional_text", ""
        except (OSError, ValueError) as e:
            return "", "degraded_worker_error", type(e).__name__
        finally:
            if process is not None and process.poll() is None:
                _kill_process_tree(process)


def _extract_one_post_isolated(row: dict, data_dir: Path) -> tuple[str, str, str]:
    """Caption fast path plus isolated media extraction."""
    raw_caption = row.get("caption", "")
    caption = "" if pd.isna(raw_caption) else str(raw_caption or "").strip()
    local_path = row.get("local_path", "")
    media_type = str(row.get("media_type", "") or "").upper()
    if local_path is None or (isinstance(local_path, float) and pd.isna(local_path)):
        local_path = ""
    if not str(local_path).strip():
        return caption, "caption_only" if caption else "no_text", ""

    full_path = data_dir / str(local_path).strip()
    if not full_path.exists():
        return caption, "degraded_missing_media", "media file missing"
    if media_type not in {"VIDEO", "IMAGE"}:
        return caption, "degraded_unsupported_media", "unsupported media type"

    text, status, detail = _run_media_worker(full_path, media_type, _worker_timeout_seconds())
    try:
        full_path.unlink(missing_ok=True)
    except OSError:
        pass
    combined = "\n".join(part for part in (caption, text) if part).strip()
    return combined, status, detail


def extract_content_for_all_posts(posts_df: pd.DataFrame, max_workers: int = 1) -> pd.DataFrame:
    """Extract every post with hard-isolated, bounded media workers.

    ``max_workers`` is retained for API compatibility, but defaults to one:
    OCR and video decoders are memory-heavy.  Every future is bounded by the
    child-process timeout, unlike the previous in-process thread pool.
    """
    df = posts_df.copy()
    rows = [row.to_dict() for _, row in df.iterrows()]
    texts = [None] * len(rows)
    statuses = [None] * len(rows)
    try:
        worker_count = max(1, min(int(max_workers), 4))
    except (TypeError, ValueError):
        worker_count = 1
    with ThreadPoolExecutor(max_workers=worker_count) as ex:
        futures = {}
        for i, row in enumerate(rows):
            print(f"  [content_extract] {i + 1}/{len(rows)} 시작", flush=True)
            futures[ex.submit(_extract_one_post_isolated, row, DATA_DIR)] = i
        for f in as_completed(futures):
            i = futures[f]
            try:
                texts[i], statuses[i], detail = f.result()
                if statuses[i].startswith("degraded"):
                    suffix = f" ({detail})" if detail else ""
                    print(
                        f"  [content_extract] {i + 1}/{len(rows)} 실패: "
                        f"{statuses[i]} — 캡션 유지{suffix}",
                        flush=True,
                    )
                else:
                    print(
                        f"  [content_extract] {i + 1}/{len(rows)} 완료: {statuses[i]}",
                        flush=True,
                    )
            except Exception as e:
                raw_caption = rows[i].get("caption", "")
                caption = "" if pd.isna(raw_caption) else str(raw_caption or "").strip()
                texts[i] = caption
                statuses[i] = "degraded_parent_error"
                print(
                    f"  [content_extract] {i + 1}/{len(rows)} 실패: "
                    f"degraded_parent_error — 캡션 유지 ({type(e).__name__})",
                    flush=True,
                )
    df["content_text"] = texts
    df["content_extraction_status"] = statuses
    return df


def pick_notable_posts(
    posts_df: pd.DataFrame,
    top_n: int = 5,
    brand_id: str | None = None,
) -> pd.DataFrame:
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
    prompt = build_notable_posts_prompt(brand_id).format(posts_text=posts_text[:6000])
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


def extract_trend_expressions(reviews: list[str], top_n: int = 10) -> list[dict]:
    """인스타 게시물 텍스트에서 트렌드적인 어구를 Gemini로 추출 (리뷰 표현 추출과 동일 형식)."""
    if not reviews:
        return []
    text_block = "\n".join(f"- {str(r)[:500]}" for r in reviews[:80])
    prompt = TREND_EXPRESSIONS_PROMPT.format(top_n=top_n, text_block=text_block)
    text = _call_gemini(prompt, label="트렌드 어구 추출", use_model=model_fast)
    if not text:
        return []
    results = []
    for line in text.strip().split("\n"):
        line = line.strip()
        if not line or not line[0].isdigit():
            continue
        line = line.lstrip("0123456789.)")
        parts = line.split("|", 1)
        expr = parts[0].strip().strip('"').strip("'")
        reason = parts[1].strip() if len(parts) > 1 else ""
        if expr:
            results.append({"expression": expr, "reason": reason})
    return results[:top_n]


def verify_trend_expressions_against_texts(
    expressions: list[dict],
    scripted_texts: list[str],
    snippet_chars: int = 80,
) -> list[dict]:
    """각 표현이 실제 수집 텍스트에 등장하는지 검증하고, 출처 스니펫을 붙인다."""
    if not scripted_texts:
        return [{**e, "verified": False, "source_snippet": None} for e in expressions]
    enriched = []
    for item in expressions:
        expr = (item.get("expression") or "").strip()
        if not expr:
            enriched.append({**item, "verified": False, "source_snippet": None})
            continue
        source_snippet = None
        verified = False
        expr_norm = " ".join(expr.split())
        for text in scripted_texts:
            t = str(text).strip()
            if not t:
                continue
            if expr in t or expr_norm in t:
                verified = True
                idx = t.find(expr) if expr in t else t.find(expr_norm)
                start = max(0, idx - snippet_chars)
                end = min(len(t), idx + len(expr) + snippet_chars)
                source_snippet = t[start:end].strip()
                if start > 0:
                    source_snippet = "…" + source_snippet
                if end < len(t):
                    source_snippet = source_snippet + "…"
                break
        enriched.append({**item, "verified": verified, "source_snippet": source_snippet})
    return enriched


def build_insights(
    posts_df: pd.DataFrame,
    keyword_top_n: int | None = 15,
    brand_id: str | None = None,
    *,
    include_warning: bool = False,
) -> tuple:
    """TF-IDF 키워드 + 주목할 만한 영상 + 트렌드 어구 생성.
    트렌드 어구는 수집 텍스트 대조로 verified/source_snippet이 붙음.

    Returns:
        Existing six values.  ``include_warning=True`` appends the optional
        extraction warning for the public insights wrapper.
    """
    def pack(*values, warning=None):
        return values + (warning,) if include_warning else values

    if posts_df.empty:
        return pack(pd.DataFrame(), pd.DataFrame(), {}, [], 0, {}, warning=None)

    t0 = time.perf_counter()
    print("  [1/3] 텍스트 추출 중...")
    df_with_content = extract_content_for_all_posts(posts_df)
    t_text = time.perf_counter() - t0
    print(f"  [소요] 텍스트 추출: {t_text:.1f}초")
    degraded_count = int(
        df_with_content["content_extraction_status"]
        .fillna("")
        .astype(str)
        .str.startswith("degraded")
        .sum()
    )
    extraction_warning = (
        f"텍스트 추출 일부 실패: {degraded_count}/{len(df_with_content)}건 "
        "— 캡션 또는 추출 가능한 텍스트만 사용"
        if degraded_count
        else None
    )
    if extraction_warning:
        print(f"  [경고] {extraction_warning}")
    has_content = df_with_content["content_text"].str.len().fillna(0) > 0
    if not has_content.any():
        print("  [경고] 추출된 텍스트 없음.")
        return pack(pd.DataFrame(), pd.DataFrame(), {}, [], 0, {}, warning=extraction_warning)

    content_text_by_media_id: dict[str, str] = {}
    if "media_id" in df_with_content.columns:
        for _, r in df_with_content.iterrows():
            mid = str(r.get("media_id", "") or "").strip()
            if not mid:
                continue
            txt = str(r.get("content_text", "") or "").strip()
            if txt:
                content_text_by_media_id[mid] = txt

    # IDF Corpus 업데이트: 인스타 게시물별 토큰을 DB에 누적 (media_id dedupe)
    try:
        from src.tfidf_corpus import update_instagram_idf_corpus

        corpus_path = update_instagram_idf_corpus(df_with_content)
        print(f"  [IDF Corpus] 업데이트: {corpus_path.name}")
    except Exception as e:
        print(f"  [IDF Corpus] 업데이트 실패: {str(e).split(chr(10))[0][:120]}")

    t0 = time.perf_counter()
    print("  [2/3] TF-IDF 키워드 계산 중...")
    keywords_df, keywords_per_post = compute_tfidf_keywords(df_with_content, top_n=keyword_top_n)
    t_tfidf = time.perf_counter() - t0
    if not keywords_df.empty:
        print(f"  트렌드 키워드 {len(keywords_df)}개")
    print(f"  [소요] TF-IDF: {t_tfidf:.1f}초")

    t0 = time.perf_counter()
    print("  [3/4] 주목할 만한 영상 선정 중...")
    notable_df = pick_notable_posts(df_with_content, top_n=5, brand_id=brand_id)
    t_notable = time.perf_counter() - t0
    if not notable_df.empty:
        print(f"  주목 영상 {len(notable_df)}건")
    print(f"  [소요] 주목 영상 선정(Gemini): {t_notable:.1f}초")

    t0 = time.perf_counter()
    print("  [4/4] 트렌드 어구 추출 중...")
    scripted_texts = (
        df_with_content["content_text"]
        .dropna()
        .replace("", pd.NA)
        .dropna()
        .astype(str)
        .tolist()
    )
    trend_expressions = extract_trend_expressions(scripted_texts, top_n=10) if scripted_texts else []
    trend_expressions = verify_trend_expressions_against_texts(trend_expressions, scripted_texts)
    n_verified = sum(1 for e in trend_expressions if e.get("verified"))
    print(f"  트렌드 어구 {len(trend_expressions)}개 (원문 출처 확인: {n_verified}개)")
    print(f"  [소요] 트렌드 어구: {time.perf_counter() - t0:.1f}초")

    return pack(
        keywords_df,
        notable_df,
        keywords_per_post,
        trend_expressions,
        len(scripted_texts),
        content_text_by_media_id,
        warning=extraction_warning,
    )


# 하위 호환: 기존 run_instagram_daily에서 사용
def extract_insights_for_posts(
    posts_df: pd.DataFrame,
    keyword_top_n: int | None = 15,
    brand_id: str | None = None,
) -> dict:
    """Return insights plus an optional media-extraction warning."""
    (
        keywords_df,
        notable_df,
        keywords_per_post,
        trend_expressions,
        scripted_texts_count,
        content_text_by_media_id,
        extraction_warning,
    ) = build_insights(
        posts_df, keyword_top_n=keyword_top_n, brand_id=brand_id, include_warning=True
    )
    return {
        "keywords": keywords_df,
        "notable": notable_df,
        "keywords_per_post": keywords_per_post,
        "trend_expressions": trend_expressions,
        "scripted_texts_count": scripted_texts_count,
        "content_text_by_media_id": content_text_by_media_id,
        "extraction_warning": extraction_warning,
    }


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
