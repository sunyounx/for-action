"""ko-sroberta 기반 어구 벡터 저장소.

과거 어구 임베딩을 로컬에 저장하고,
오늘 어구와의 코사인 유사도를 비교하여 의미적으로 새로운 표현을 탐지합니다.
"""

import json
import pickle
import warnings
from datetime import datetime
from pathlib import Path

import numpy as np

from src.config import BASE_DIR

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

VECTORS_PATH = DATA_DIR / "phrase_vectors.pkl"
SHOWN_PATH = DATA_DIR / "shown_expressions.json"

SIMILARITY_THRESHOLD = 0.7

_model = None


def _get_model():
    """ko-sroberta 모델을 lazy-load합니다."""
    global _model
    if _model is None:
        warnings.filterwarnings("ignore", category=FutureWarning)
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer("jhgan/ko-sroberta-multitask")
    return _model


def _load_vectors():
    if not VECTORS_PATH.exists():
        return None
    with open(VECTORS_PATH, "rb") as f:
        return pickle.load(f)


def _save_vectors(data):
    with open(VECTORS_PATH, "wb") as f:
        pickle.dump(data, f)


def _load_shown():
    if not SHOWN_PATH.exists():
        return []
    with open(SHOWN_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def reset_shown():
    """shown_expressions.json을 초기화합니다 (빈 배열로 덮어씀)."""
    with open(SHOWN_PATH, "w", encoding="utf-8") as f:
        json.dump([], f, ensure_ascii=False, indent=2)


def has_vectors():
    """phrase_vectors.pkl이 존재하는지 확인합니다."""
    return VECTORS_PATH.exists()


def bootstrap(phrases):
    """과거 어구를 벡터화하여 phrase_vectors.pkl에 저장합니다.

    Args:
        phrases: generic 필터링 완료된 어구 리스트
    """
    if not phrases:
        print("  [EmbeddingStore] 저장할 어구가 없습니다.")
        return

    unique = list(set(phrases))
    model = _get_model()

    print(f"  벡터화 중... ({len(unique)}개 어구)")
    vectors = model.encode(unique, show_progress_bar=True, batch_size=128)

    _save_vectors({"phrases": unique, "vectors": np.array(vectors)})
    print(f"  저장 완료: {VECTORS_PATH}")


def find_novel(today_phrases, threshold=SIMILARITY_THRESHOLD, top_n=10):
    """오늘 어구를 벡터화하고 과거 벡터와 비교하여 신규 표현을 반환합니다.

    유사도 < threshold인 어구만 신규로 판별합니다.
    이전에 노출된 표현(shown_expressions.json)은 제외합니다.

    Returns:
        list[dict]: [{"phrase": str, "max_similarity": float}, ...]
        유사도가 낮은 순(가장 새로운 것 먼저)으로 정렬.
    """
    data = _load_vectors()
    if data is None:
        print("  [EmbeddingStore] phrase_vectors.pkl이 없습니다. 자동 bootstrap이 필요합니다.")
        return []

    shown_set = {item["expression"] for item in _load_shown()}

    candidates = list(set(p for p in today_phrases if p not in shown_set))
    if not candidates:
        return []

    model = _get_model()
    today_vectors = model.encode(candidates)
    hist_vectors = data["vectors"]

    today_norm = today_vectors / (np.linalg.norm(today_vectors, axis=1, keepdims=True) + 1e-10)
    hist_norm = hist_vectors / (np.linalg.norm(hist_vectors, axis=1, keepdims=True) + 1e-10)

    sim_matrix = today_norm @ hist_norm.T
    max_sims = sim_matrix.max(axis=1)

    results = []
    for i, phrase in enumerate(candidates):
        if max_sims[i] < threshold:
            results.append({
                "phrase": phrase,
                "max_similarity": round(float(max_sims[i]), 3),
            })

    results.sort(key=lambda x: x["max_similarity"])
    return results[:top_n]


def save_shown(expressions):
    """노출된 표현을 shown_expressions.json에 기록합니다.

    Args:
        expressions: 노출할 표현 문자열 리스트
    """
    existing = _load_shown()
    today = datetime.now().strftime("%Y-%m-%d")
    for expr in expressions:
        existing.append({"expression": expr, "date": today})
    with open(SHOWN_PATH, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)


def mark_shown_in_vectors(phrases):
    """노출된 표현(TOP 10)을 과거 벡터에 추가하여 다음 날 신규로 뜨지 않게 합니다.

    11위 이하 표현은 추가하지 않으므로 내일 재등장 가능합니다.
    """
    if not phrases:
        return
    data = _load_vectors()
    if data is None:
        return

    model = _get_model()
    new_vectors = model.encode(phrases)

    data["phrases"] = data["phrases"] + list(phrases)
    data["vectors"] = np.vstack([data["vectors"], np.array(new_vectors)])
    _save_vectors(data)
