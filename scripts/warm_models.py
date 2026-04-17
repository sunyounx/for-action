"""Build step: download sentence-transformers + EasyOCR weights into models/ (baked into deploy image)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
ST_PATH = MODELS / "ko-sroberta-multitask"
EASYOCR_DIR = MODELS / "easyocr"


def main() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    EASYOCR_DIR.mkdir(parents=True, exist_ok=True)

    from sentence_transformers import SentenceTransformer

    SentenceTransformer("jhgan/ko-sroberta-multitask").save(str(ST_PATH))

    import easyocr

    easyocr.Reader(
        ["ko", "en"],
        gpu=False,
        verbose=False,
        model_storage_directory=str(EASYOCR_DIR),
        download_enabled=True,
    )
    print("warm-up complete")


if __name__ == "__main__":
    main()
