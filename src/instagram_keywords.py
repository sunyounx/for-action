"""Instagram TF-IDF 키워드 + engagement 집계. IDF는 리뷰 corpus 기반."""

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer

from src.analyzer import extract_keywords
from src.config import BASE_DIR

# 인스타 전용 stopwords (트렌드에서 제외)
INSTA_STOPWORDS = {
    "인스타", "인스타그램", "릴스", "스토리", "포스트", "팔로우", "좋아요", "댓글",
    "해시태그", "해시", "태그", "dm", "dm", "링크", "프로필", "계정",
}

KEYWORD_EXCLUDE_PATH = BASE_DIR / "data" / "instagram_keyword_exclude.txt"


def _load_keyword_exclude() -> set[str]:
    """제거 단어 리스트 로드 (data/instagram_keyword_exclude.txt). 직접 편집 가능."""
    out = set(INSTA_STOPWORDS)
    if not KEYWORD_EXCLUDE_PATH.exists():
        return out
    try:
        with open(KEYWORD_EXCLUDE_PATH, encoding="utf-8") as f:
            for line in f:
                w = line.strip().split("#")[0].strip()
                if w:
                    out.add(w)
    except Exception:
        pass
    return out


REVIEWS_CACHE_PATH = BASE_DIR / "data" / "reviews_cache.parquet"
SAMPLE_CSV_PATH = BASE_DIR / "sample.csv"
MIN_REVIEW_CORPUS_DOCS = 10  # 이 수 이상이면 리뷰 IDF 사용


def _load_review_corpus() -> list[str]:
    """리뷰 corpus 로드 (IDF 계산용).

    우선순위:
    1) 누적 TF-IDF corpus (data/reviews_tfidf_corpus.parquet의 tokens)
    2) 하위호환: reviews_cache.parquet(content) → sample.csv(content)
    """
    try:
        from src.tfidf_corpus import load_reviews_corpus_tokens

        tokens_docs = load_reviews_corpus_tokens()
        if tokens_docs:
            return tokens_docs
    except Exception:
        pass

    corpus = []
    if REVIEWS_CACHE_PATH.exists():
        try:
            df = pd.read_parquet(REVIEWS_CACHE_PATH)
            if "content" in df.columns and not df.empty:
                corpus = [" ".join(_tokenizer(t)) for t in df["content"].dropna().astype(str).tolist() if str(t).strip()]
        except Exception:
            pass
    if not corpus and SAMPLE_CSV_PATH.exists():
        try:
            df = pd.read_csv(SAMPLE_CSV_PATH, encoding="utf-8-sig")
            if "content" in df.columns and not df.empty:
                corpus = [" ".join(_tokenizer(t)) for t in df["content"].dropna().astype(str).tolist() if str(t).strip()]
        except Exception:
            pass
    return corpus


# analyzer: 공백으로 구분된 키워드 문자열을 그대로 사용
def _tokenizer(text, exclude: set[str] | None = None):
    """텍스트 → Kiwi 키워드 리스트 (stopwords + 제거 리스트 제외)."""
    exc = exclude or _load_keyword_exclude()
    kw = extract_keywords(text)
    return [w for w in kw if w not in exc]


def compute_tfidf_keywords(
    posts_df: pd.DataFrame,
    content_col: str = "content_text",
    top_n: int | None = 20,
    per_post_top_k: int = 5,
) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """게시물별 content_text에서 TF-IDF 키워드 추출 + engagement 집계.

    Args:
        posts_df: content_text, like_count, comments_count, media_id 컬럼 필요
        content_col: 텍스트 컬럼명
        top_n: 전체 상위 키워드 개수. None이면 전체 반환
        per_post_top_k: 게시물별 상위 키워드 개수

    Returns:
        (keywords_df, keywords_per_post): keywords_df + media_id별 트렌드 키워드
    """
    empty_result = pd.DataFrame(), {}
    if posts_df.empty or content_col not in posts_df.columns:
        return empty_result

    exclude = _load_keyword_exclude()
    # 문서 = 게시물 1건, 토큰화 (제거 리스트 적용)
    docs = []
    for text in posts_df[content_col].fillna(""):
        tokens = _tokenizer(str(text), exclude=exclude)
        docs.append(" ".join(tokens))

    # 빈 문서 제외
    valid_mask = [bool(d.strip()) for d in docs]
    if not any(valid_mask):
        return pd.DataFrame(), {}

    valid_docs = [d for d, v in zip(docs, valid_mask) if v]
    valid_df = posts_df[valid_mask].reset_index(drop=True)

    if len(valid_docs) < 2:
        # 문서 1개면 TF-IDF 의미 없음 → 빈도 기반
        from collections import Counter
        all_kw = []
        for d in valid_docs:
            all_kw.extend(d.split())
        cnt = Counter(all_kw)
        n = top_n if top_n is not None else len(cnt)
        rows = [
            {
                "keyword": k,
                "tfidf_score": c / max(len(all_kw), 1),
                "like_sum": valid_df["like_count"].sum() if "like_count" in valid_df else 0,
                "comment_sum": valid_df["comments_count"].sum() if "comments_count" in valid_df else 0,
                "doc_count": 1,
            }
            for k, c in cnt.most_common(n)
        ]
        kws_per_post = {}
        if "media_id" in valid_df.columns and len(valid_df) > 0:
            mid = str(valid_df.iloc[0].get("media_id", ""))
            kws_per_post[mid] = [k for k, _ in cnt.most_common(per_post_top_k)]
        return pd.DataFrame(rows), kws_per_post

    vectorizer = TfidfVectorizer(
        analyzer=lambda doc: doc.split(),
        max_features=None if top_n is None else 500,
        min_df=1,
    )

    # IDF: 리뷰 corpus 기반 (도메인에서 희소한 키워드 = 트렌드)
    # top_n=None(전체)일 때는 인스타 게시물만으로 fit → 인스타에서 추출한 모든 키워드 반환
    review_raw = _load_review_corpus()
    review_docs = [" ".join(_tokenizer(t, exclude=exclude)) for t in review_raw if t.strip()]
    use_review_idf = top_n is not None and len(review_docs) >= MIN_REVIEW_CORPUS_DOCS

    if use_review_idf:
        vectorizer.fit(review_docs)
        X = vectorizer.transform(valid_docs)
        print(f"  [IDF] 리뷰 corpus {len(review_docs)}건 기준")
    else:
        X = vectorizer.fit_transform(valid_docs)
        if top_n is None:
            print(f"  [IDF] 인스타 게시물 기준 (전체 키워드)")

    terms = vectorizer.get_feature_names_out()
    idf = vectorizer.idf_

    # 트렌드 키워드: 많이 등장한 게 아니라 희소·특이한 키워드 우선
    # max(TF-IDF) * IDF^1.5 → 적은 문서에 등장한 키워드에 가중치
    max_per_col = X.max(axis=0)
    tfidf_max = max_per_col.toarray().ravel() if hasattr(max_per_col, "toarray") else np.asarray(max_per_col).ravel()
    idf_arr = np.asarray(idf).ravel()
    scores = (tfidf_max * (idf_arr ** 1.5)).astype(float)
    idx = np.argsort(-scores)[:top_n] if top_n is not None else np.argsort(-scores)

    # 키워드별 engagement: 해당 키워드가 등장한 게시물들의 like/comment 합
    keyword_to_posts = {}
    for i, doc in enumerate(valid_docs):
        words = set(doc.split())
        for w in words:
            if w in terms:
                keyword_to_posts.setdefault(w, []).append(i)

    rows = []
    for i in idx:
        kw = terms[i]
        score = float(scores[i])
        post_indices = keyword_to_posts.get(kw, [])
        sub = valid_df.iloc[post_indices]
        like_sum = sub["like_count"].sum() if "like_count" in sub else 0
        comment_sum = sub["comments_count"].sum() if "comments_count" in sub else 0
        rows.append({
            "keyword": kw,
            "tfidf_score": round(score, 4),
            "like_sum": int(like_sum),
            "comment_sum": int(comment_sum),
            "doc_count": len(post_indices),
        })

    # 게시물별 상위 키워드 (OCR+전사+프레임에서 추출한 트렌드 키워드)
    keywords_per_post = {}
    if "media_id" in valid_df.columns:
        for i in range(X.shape[0]):
            row = X.getrow(i)
            if row.nnz == 0:
                continue
            col_indices = row.indices
            values = row.data
            sorted_idx = np.argsort(values)[::-1][:per_post_top_k]
            top_terms = [terms[col_indices[j]] for j in sorted_idx]
            media_id = str(valid_df.iloc[i].get("media_id", ""))
            if media_id:
                keywords_per_post[media_id] = top_terms

    return pd.DataFrame(rows), keywords_per_post
