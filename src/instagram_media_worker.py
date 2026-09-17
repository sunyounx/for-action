"""Disposable Instagram media text worker.

This module is intentionally separate from ``instagram_insights``.  Starting
it with ``python -m`` avoids importing the parent pipeline's pandas/Gemini
models before the process boundary is established.  The parent kills this
process group on timeout; the Linux parent-death signal also prevents an
orphan if the six-hour pipeline watchdog kills the parent first.
"""

import argparse
import json
import os
import signal
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# One disposable worker at a time is the default; cap native math fan-out too.
# Set before importing pydub, EasyOCR, torch, or numpy.
for _thread_env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ[_thread_env] = "1"


def _install_parent_death_signal() -> None:
    if os.name != "posix":
        return
    try:
        import ctypes

        libc = ctypes.CDLL(None)
        # SIGKILL is intentional: Python signal handlers cannot run while
        # native OCR/BLAS code is blocked.  Media helpers additionally set
        # this same flag when spawned, so they cannot outlive the worker.
        libc.prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
        if os.getppid() == 1:
            os.kill(os.getpid(), signal.SIGKILL)
    except (AttributeError, OSError, ValueError):
        # The parent still kills the dedicated process group.  This fallback
        # is for non-Linux POSIX systems where prctl is unavailable.
        return


def _request_timeout() -> float:
    try:
        return max(1.0, float(os.getenv("GEMINI_REQUEST_TIMEOUT_SEC", "90")))
    except (TypeError, ValueError):
        return 90.0


def _wait_file_active(genai, uploaded, timeout_s: int = 120, poll_s: float = 3.0) -> bool:
    name = getattr(uploaded, "name", None)
    if not name:
        return True
    import time

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            current = genai.get_file(name)
            state = getattr(getattr(current, "state", None), "name", None)
            state = state or str(getattr(current, "state", "") or "")
            if "ACTIVE" in state:
                return True
            if "FAILED" in state:
                return False
        except Exception:
            pass
        time.sleep(poll_s)
    return False


def _gemini_video_text(media_path: Path) -> str:
    import google.generativeai as genai

    genai.configure(api_key=os.getenv("GEMINI_API_KEY", ""))
    model = genai.GenerativeModel("gemini-2.5-flash")
    mime_map = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
    uploaded = None
    try:
        uploaded = genai.upload_file(
            str(media_path),
            mime_type=mime_map.get(media_path.suffix.lower(), "video/mp4"),
        )
        if not _wait_file_active(genai, uploaded):
            raise RuntimeError("Gemini video file did not become ACTIVE")
        response = model.generate_content(
            [
                uploaded,
                """이 영상에서 다음을 추출해 주세요:
1. 음성 전사: 말하는 내용을 문자 그대로 전사
2. 화면 텍스트: 자막, 그래픽, 오버레이 등 화면에 보이는 모든 텍스트

각각 구분해서 출력해 주세요. 형식:
[전사]
(음성 내용)

[화면 텍스트]
(화면에 보이는 텍스트들)
""",
            ],
            request_options={"timeout": _request_timeout()},
        )
        return (response.text or "").strip()
    finally:
        if uploaded is not None:
            try:
                genai.delete_file(uploaded.name)
            except Exception:
                pass


def _gemini_transcript(audio_path: Path) -> str:
    import google.generativeai as genai

    genai.configure(api_key=os.getenv("GEMINI_API_KEY", ""))
    model = genai.GenerativeModel("gemini-2.5-flash")
    uploaded = None
    try:
        uploaded = genai.upload_file(
            str(audio_path),
            mime_type="audio/mpeg",
        )
        if not _wait_file_active(genai, uploaded, timeout_s=60, poll_s=2.0):
            raise RuntimeError("Gemini audio file did not become ACTIVE")
        response = model.generate_content(
            [
                uploaded,
                "아래 오디오의 내용을 문자 그대로 전사(transcription)해주세요.\n"
                "말하는 내용을 빠짐없이 텍스트로 옮겨주세요. 음성만 전사하고, 추가 설명은 하지 마세요.",
            ],
            request_options={"timeout": _request_timeout()},
        )
        return (response.text or "").strip()
    finally:
        if uploaded is not None:
            try:
                genai.delete_file(uploaded.name)
            except Exception:
                pass


def _extract_video(media_path: Path) -> tuple[str, bool]:
    mode = (os.getenv("INSTAGRAM_VIDEO_MODE", "both") or "both").strip().lower()
    if mode == "gemini":
        return _gemini_video_text(media_path), False

    parts = []
    degraded = False
    if mode in ("transcript", "both"):
        audio_path = None
        try:
            fd, temp_audio = tempfile.mkstemp(prefix="insta_audio_", suffix=".mp3")
            os.close(fd)
            audio_path = Path(temp_audio)
            ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
            kwargs = {"capture_output": True, "timeout": 120, "check": False}
            if os.name == "posix":
                kwargs["preexec_fn"] = _set_child_parent_death_signal
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(media_path),
                    "-vn",
                    "-acodec",
                    "libmp3lame",
                    str(audio_path),
                ],
                **kwargs,
            )
            if not audio_path.exists() or audio_path.stat().st_size == 0:
                raise RuntimeError("audio extraction failed")
            try:
                transcript = _gemini_transcript(audio_path)
            except Exception:
                transcript = ""
                degraded = True
            if transcript:
                parts.append(transcript)
        except Exception:
            degraded = True
        finally:
            if audio_path is not None:
                try:
                    audio_path.unlink(missing_ok=True)
                except OSError:
                    pass
    if mode in ("ocr", "both"):
        # Importing subtitle_extractor here is deliberate: EasyOCR is loaded
        # only inside this disposable worker.
        from src.subtitle_extractor import extract_subtitles_from_video

        subtitles = extract_subtitles_from_video(media_path, fps=0.5, strict=True)
        if subtitles:
            parts.append(subtitles.strip())
    return "\n".join(parts).strip(), degraded


def _set_child_parent_death_signal() -> None:
    """Install PDEATHSIG in ffmpeg children before exec."""
    if os.name != "posix":
        return
    try:
        import ctypes

        ctypes.CDLL(None).prctl(1, signal.SIGKILL)
    except (AttributeError, OSError, ValueError):
        return


def _extract_image(media_path: Path) -> str:
    from src.subtitle_extractor import extract_text_from_image

    return (extract_text_from_image(media_path, strict=True) or "").strip()


def run(input_path: Path, output_path: Path) -> int:
    _install_parent_death_signal()
    try:
        payload = json.loads(input_path.read_text(encoding="utf-8"))
        media_path = Path(str(payload["media_path"]))
        media_type = str(payload["media_type"]).upper()
        if not media_path.exists():
            raise FileNotFoundError("media file missing")
        if media_type == "VIDEO":
            text, degraded = _extract_video(media_path)
        elif media_type == "IMAGE":
            text = _extract_image(media_path)
            degraded = False
        else:
            raise ValueError("unsupported media type")
        output_path.write_text(
            json.dumps({"ok": True, "text": text, "degraded": degraded}, ensure_ascii=False),
            encoding="utf-8",
        )
        return 0
    except Exception:
        # Details stay in the parent status/log as a generic worker failure;
        # never serialize API responses or filenames to pipeline output.
        try:
            output_path.write_text(json.dumps({"ok": False}), encoding="utf-8")
        except OSError:
            pass
        return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    return run(Path(args.input), Path(args.output))


if __name__ == "__main__":
    sys.exit(main())