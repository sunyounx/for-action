"""ko-sroberta 기반 어구 벡터 저장소.

과거 어구 임베딩을 DB에 저장하고,
오늘 어구와의 코사인 유사도를 비교하여 의미적으로 새로운 표현을 탐지합니다.
"""

import os
import pickle
import warnings
from datetime import datetime

import numpy as np

from src import db

SIMILARITY_THRESHOLD = 0.7

MODEL_DIR = os.path.join(os.path.dirname(__file__), "..", "models", "ko-sroberta-multitask")

_model = None


def _get_model():
    """ko-sroberta 모델을 lazy-load합니다. 로컬 캐시가 있으면 우선 사용합니다."""
    global _model
    if _model is None:
        warnings.filterwarnings("ignore", category=FutureWarning)
        from sentence_transformers import SentenceTransformer

        if os.path.exists(MODEL_DIR):
            _model = SentenceTransformer(MODEL_DIR)
        else:
            _model = SentenceTransformer("jhgan/ko-sroberta-multitask")
            _model.save(MODEL_DIR)
    return _model


def _load_vectors():
    cols, rows = db.execute(
        "SELECT data FROM phrase_vectors ORDER BY id DESC LIMIT 1", fetch=True
    )
    if not rows or rows[0][0] is None:
        return None
    return pickle.loads(bytes(rows[0][0]))


def _save_vectors(data):
    blob = pickle.dumps(data)
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM phrase_vectors")
            cur.execute(
                "INSERT INTO phrase_vectors (data) VALUES (%s)",
                (blob,),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        db.put_conn(conn)


def _load_shown():
    cols, rows = db.execute(
        "SELECT expression, date FROM shown_expressions ORDER BY id", fetch=True
    )
    if not rows:
        return []
    return [{"expression": r[0], "date": r[1]} for r in rows]


def reset_shown():
    """shown_expressions를 초기화합니다."""
    db.execute("DELETE FROM shown_expressions")


def has_vectors():
    """phrase_vectors 데이터가 존재하는지 확인합니다."""
    cols, rows = db.execute("SELECT COUNT(*) FROM phrase_vectors", fetch=True)
    return rows[0][0] > 0 if rows else False


def bootstrap(phrases):
    """과거 어구를 벡터화하여 DB에 저장합니다.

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
    print(f"  저장 완료: phrase_vectors (DB)")


def find_novel(today_phrases, threshold=SIMILARITY_THRESHOLD, top_n=10):
    """오늘 어구를 벡터화하고 과거 벡터와 비교하여 신규 표현을 반환합니다.

    유사도 < threshold인 어구만 신규로 판별합니다.
    이전에 노출된 표현(shown_expressions)은 제외합니다.

    Returns:
        list[dict]: [{"phrase": str, "max_similarity": float}, ...]
        유사도가 낮은 순(가장 새로운 것 먼저)으로 정렬.
    """
    data = _load_vectors()
    if data is None:
        print("  [EmbeddingStore] phrase_vectors가 없습니다. 자동 bootstrap이 필요합니다.")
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
    """노출된 표현을 shown_expressions에 기록합니다.

    Args:
        expressions: 노출할 표현 문자열 리스트
    """
    today = datetime.now().strftime("%Y-%m-%d")
    params = [(expr, today) for expr in expressions]
    db.executemany(
        "INSERT INTO shown_expressions (expression, date) VALUES (%s, %s)",
        params,
    )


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
