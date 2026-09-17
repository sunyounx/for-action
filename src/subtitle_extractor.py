"""영상에서 번인 자막 추출 - ffmpeg 프레임 추출 + EasyOCR."""

import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from src.config import BASE_DIR

# 빌드 시 scripts/warm_models.py 가 채운 경로와 동일 (Replit ~/.EasyOCR 대신 프로젝트 models 고정)
EASYOCR_MODEL_STORAGE = BASE_DIR / "models" / "easyocr"

# EasyOCR Reader 싱글톤 (한 번만 로드, 재사용)
_ocr_reader = None


def _set_parent_death_signal() -> None:
    """Prevent ffmpeg from surviving a killed media worker on Linux."""
    if os.name != "posix":
        return
    try:
        import ctypes

        ctypes.CDLL(None).prctl(1, signal.SIGKILL)
    except (AttributeError, OSError, ValueError):
        return


def _get_ocr_reader(lang=None):
    """EasyOCR Reader를 한 번만 로드하고 재사용합니다."""
    global _ocr_reader
    if _ocr_reader is None:
        try:
            import easyocr
            _ocr_reader = easyocr.Reader(
                lang or ["ko", "en"],
                gpu=False,
                verbose=False,
                model_storage_directory=str(EASYOCR_MODEL_STORAGE),
                download_enabled=False,
            )
        except ImportError:
            print("  [OCR] easyocr 미설치. pip install easyocr")
            return None
        except Exception as e:
            print(f"  [OCR] EasyOCR 초기화 실패: {e}")
            return None
    return _ocr_reader


def extract_frames_from_video(video_path: Path, fps: float = 0.5, max_frames: int = 15) -> tuple[list[Path], Path | None]:
    """영상에서 N초마다 프레임 추출.

    Args:
        video_path: 영상 파일 경로
        fps: 초당 프레임 수 (1 = 1초당 1장)
        max_frames: 최대 프레임 수

    Returns:
        (추출된 프레임 경로 리스트, 임시 디렉토리 경로)
    """
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    out_dir = Path(tempfile.mkdtemp(prefix="insta_frames_"))
    out_pattern = str(out_dir / "frame_%04d.png")

    try:
        cmd = [
            ffmpeg,
            "-y",
            "-i", str(video_path),
            "-vf", f"fps={fps}",
            "-frames:v", str(max_frames),
            "-q:v", "2",
            out_pattern,
        ]
        run_kwargs = {"capture_output": True, "timeout": 120, "check": False}
        if os.name == "posix":
            run_kwargs["preexec_fn"] = _set_parent_death_signal
        subprocess.run(cmd, **run_kwargs)
        frames = sorted(out_dir.glob("frame_*.png"))
        return frames, out_dir
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        print(f"  [프레임 추출] 실패: {e}")
        return [], out_dir


def extract_subtitles_from_video(
    video_path: Path, fps: float = 0.5, lang: list = None, strict: bool = False
) -> str:
    """영상에서 번인 자막 추출 (EasyOCR).

    Args:
        video_path: 영상 파일 경로
        fps: 초당 프레임 수 (1 = 1초당 1장)
        lang: 언어 리스트 (기본: ["ko", "en"])

    Returns:
        추출된 자막 텍스트 (중복 제거, 정렬)
    """
    if lang is None:
        lang = ["ko", "en"]

    frames, out_dir = extract_frames_from_video(video_path, fps=fps)
    if not frames:
        if out_dir and out_dir.exists():
            try:
                shutil.rmtree(out_dir, ignore_errors=True)
            except Exception:
                pass
        return ""

    reader = _get_ocr_reader(lang)
    if reader is None:
        if out_dir and out_dir.exists():
            try:
                shutil.rmtree(out_dir, ignore_errors=True)
            except Exception:
                pass
        if strict:
            raise RuntimeError("EasyOCR initialization failed")
        return ""

    seen = set()
    lines = []

    try:
        for frame_path in frames:
            result = reader.readtext(str(frame_path))
            for (_, text, _) in result:
                text = text.strip()
                if text and len(text) >= 2 and text not in seen:
                    seen.add(text)
                    lines.append(text)
    finally:
        if out_dir and out_dir.exists():
            try:
                shutil.rmtree(out_dir, ignore_errors=True)
            except Exception:
                pass

    # 중복·순서 유지하며 정리
    return "\n".join(lines).strip()


def extract_text_from_image(
    image_path: Path, lang: list = None, strict: bool = False
) -> str:
    """이미지에서 텍스트 추출 (EasyOCR).

    Args:
        image_path: 이미지 파일 경로
        lang: 언어 리스트 (기본: ["ko", "en"])

    Returns:
        추출된 텍스트
    """
    if lang is None:
        lang = ["ko", "en"]

    if not image_path.exists():
        return ""

    reader = _get_ocr_reader(lang)
    if reader is None:
        if strict:
            raise RuntimeError("EasyOCR initialization failed")
        return ""

    result = reader.readtext(str(image_path))
    lines = []
    for (_, text, _) in result:
        text = text.strip()
        if text and len(text) >= 2:
            lines.append(text)
    return "\n".join(lines).strip()