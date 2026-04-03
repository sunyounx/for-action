import hashlib
import os
import pickle
import re
from collections import Counter
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import pandas as pd
from kiwipiepy import Kiwi
from sklearn.feature_extraction.text import TfidfVectorizer
from wordcloud import WordCloud

import platform

from src.config import BASE_DIR, OUTPUT_DIR

DATA_DIR = BASE_DIR / "data"
KEYWORD_CACHE_PATH = DATA_DIR / "keyword_cache.pkl"

if platform.system() == "Windows":
    FONT_PATH = "C:/Windows/Fonts/malgun.ttf"
else:
    FONT_PATH = "/usr/share/fonts/truetype/nanum/NanumGothic.ttf"
    if not os.path.exists(FONT_PATH):
        _noto_path = "/nix/store/kyl7w995sgh16pi56izpk630jfrzfnsg-noto-fonts-cjk-sans-2.004/share/fonts/opentype/noto-cjk/NotoSansCJK-VF.otf.ttc"
        if os.path.exists(_noto_path):
            FONT_PATH = _noto_path

if os.path.exists(FONT_PATH):
    try:
        fm.fontManager.addfont(FONT_PATH)
        matplotlib.rcParams["font.family"] = fm.FontProperties(fname=FONT_PATH).get_name()
    except (RuntimeError, Exception):
        pass
matplotlib.rcParams["axes.unicode_minus"] = False

NOUN_TAGS = {"NNG", "NNP", "SL"}  # SL: 외래어 (TMI, OMG 등)
ADJ_TAGS = {"VA"}
STOPWORDS = {"것", "거", "수", "때", "듯", "중", "번", "곳", "점", "게", "좀"}

# 트렌드 키워드에서 제외할 일반적 리뷰어 톤 단어
GENERIC_KEYWORDS = {
    "효과", "맛있다", "맛", "포장", "배송", "구매", "주문", "편하다", "좋다", "만족", "기대", "꾸준", "재구매", "추천",
    "빠르다", "감사", "섭취", "복용", "도움", "꼼꼼", "깔끔", "제품", "리뷰", "등록", "네이버", "페이",
}

kiwi = Kiwi()

_keyword_cache = {}
_keyword_cache_dirty = False


def _load_keyword_cache():
    """키워드 캐시를 로드합니다."""
    global _keyword_cache
    if KEYWORD_CACHE_PATH.exists():
        try:
            with open(KEYWORD_CACHE_PATH, "rb") as f:
                _keyword_cache = pickle.load(f)
        except Exception:
            _keyword_cache = {}


def _save_keyword_cache():
    """키워드 캐시를 저장합니다."""
    global _keyword_cache_dirty
    if not _keyword_cache_dirty or not _keyword_cache:
        return
    DATA_DIR.mkdir(exist_ok=True)
    try:
        with open(KEYWORD_CACHE_PATH, "wb") as f:
            pickle.dump(_keyword_cache, f)
        _keyword_cache_dirty = False
    except Exception:
        pass


def extract_keywords(text):
    """명사 + 핵심 형용사를 추출합니다."""
    tokens = kiwi.tokenize(text)
    keywords = []
    for t in tokens:
        if t.tag in NOUN_TAGS and len(t.form) >= 2 and t.form not in STOPWORDS:
            keywords.append(t.form)
        elif t.tag in ADJ_TAGS and len(t.form) >= 2:
            keywords.append(t.form + "다")
    return keywords


def extract_keywords_cached(text):
    """extract_keywords 결과를 캐시합니다. historical_df 대량 처리 시 사용."""
    global _keyword_cache, _keyword_cache_dirty
    if not _keyword_cache and KEYWORD_CACHE_PATH.exists():
        _load_keyword_cache()
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if key in _keyword_cache:
        return _keyword_cache[key]
    result = extract_keywords(text)
    _keyword_cache[key] = result
    _keyword_cache_dirty = True
    return result


def frequency_analysis(df, top_n=20):
    """단순 등장 빈도 분석."""
    all_keywords = []
    for content in df["content"]:
        all_keywords.extend(extract_keywords(content))

    counter = Counter(all_keywords)
    result = pd.DataFrame(counter.most_common(top_n), columns=["keyword", "count"])

    print(f"\n[ 등장 빈도 TOP {top_n} ]")
    for _, row in result.iterrows():
        bar = "█" * (row["count"])
        print(f"  {row['keyword']:10s} {row['count']:3d} {bar}")

    return result


def tfidf_analysis(df, top_n=20, corpus_brand_id: str | None = None):
    """TF-IDF 분석. 각 리뷰를 문서로 취급.

    기본 동작:
    - 누적 코퍼스(`data/reviews_tfidf_corpus.parquet`)가 있으면 그 코퍼스로 IDF를 fit
    - 오늘 df는 transform 대상으로만 사용 (Teams/리포트용)

    누적 코퍼스가 없으면 기존처럼 오늘 df로 fit.
    """
    tokenized = df["content"].apply(lambda x: " ".join(extract_keywords(x)))

    # 누적 코퍼스 기반 IDF (가능하면 사용)
    corpus_docs = []
    try:
        from src.tfidf_corpus import load_reviews_corpus_tokens

        corpus_docs = load_reviews_corpus_tokens(corpus_brand_id)
    except Exception:
        corpus_docs = []

    use_corpus_idf = len(corpus_docs) >= 10
    vectorizer = TfidfVectorizer(analyzer=lambda doc: doc.split())
    if use_corpus_idf:
        vectorizer.fit(corpus_docs)
        tfidf_matrix = vectorizer.transform(tokenized)
        print(f"\n[ TF-IDF ] IDF fit on accumulated corpus ({len(corpus_docs)} docs)")
    else:
        tfidf_matrix = vectorizer.fit_transform(tokenized)
        print(f"\n[ TF-IDF ] IDF fit on today's data ({len(tokenized)} docs)")

    feature_names = vectorizer.get_feature_names_out()

    scores = tfidf_matrix.mean(axis=0).A1
    tfidf_df = pd.DataFrame({"keyword": feature_names, "tfidf_score": scores})
    tfidf_df = tfidf_df.sort_values("tfidf_score", ascending=False).head(top_n)
    tfidf_df = tfidf_df.reset_index(drop=True)

    print(f"\n[ TF-IDF TOP {top_n} ]")
    for _, row in tfidf_df.iterrows():
        bar = "█" * int(row["tfidf_score"] * 50)
        try:
            print(f"  {row['keyword']:10s} {row['tfidf_score']:.4f} {bar}")
        except UnicodeEncodeError:
            # 일부 Windows 콘솔(cp1252 등)에서 한글 출력 시 실패할 수 있음
            pass

    return tfidf_df


def sentiment_keywords(df, top_n=15):
    """감정별 키워드 추출. 긍정/중립/부정 리뷰에서 각각 키워드 추출."""
    results = {}
    for sentiment in df["감정 분석"].unique():
        subset = df[df["감정 분석"] == sentiment]
        all_keywords = []
        for content in subset["content"]:
            all_keywords.extend(extract_keywords(content))

        counter = Counter(all_keywords)
        top = counter.most_common(top_n)
        results[sentiment] = pd.DataFrame(top, columns=["keyword", "count"])

        print(f"\n[ {sentiment} 리뷰 키워드 TOP {top_n} ] ({len(subset)}건)")
        for kw, cnt in top:
            bar = "█" * cnt
            print(f"  {kw:10s} {cnt:3d} {bar}")

    return results


def extract_phrases(text, min_words=2, max_words=24):
    """리뷰 원문에서 카피에 활용 가능한 절(clause) 단위 표현을 추출합니다.

    연속 공백(2개 이상)만 분리 → 여러 문장이 한 덩어리로 묶여 더 긴 표현 추출.
    max_words=24: 다문장 블록까지 포함.
    """
    import re as _re
    # 연속 공백만 분리 (문장 끝·쉼표·이모티콘 제외) → 최대한 긴 절
    clauses = _re.split(r"\s{2,}", text)

    CONTENT_TAGS = {"NNG", "NNP", "VA", "VV"}
    phrases = []

    for clause in clauses:
        clause = clause.strip()
        if not clause:
            continue
        words = clause.split()
        if not (min_words <= len(words) <= max_words):
            continue

        tokens = kiwi.tokenize(clause)
        content_count = sum(1 for t in tokens if t.tag in CONTENT_TAGS)
        if content_count >= 1:
            phrases.append(clause)

    return phrases


# --- 뻔한 표현 필터 ---
# 부분 매칭으로 사용: 단어 안에 이 문자열이 포함되면 generic
GENERIC_STEMS = {
    "좋아", "좋습니", "좋다", "좋고", "좋은", "좋네", "좋겠",
    "맛있", "맛나", "맛도",
    "먹고", "먹어", "먹습니", "먹는", "먹기", "먹을", "먹으",
    "배송", "빠르", "빨라",
    "포장", "꼼꼼", "깔끔",
    "구매", "주문", "시켰", "시킬", "샀어", "샀는",
    "추천", "만족", "감사", # "감동",
    "편하", "편해", "편리",
    "재구매", "재주문",
    "효과", "도움",
    "기대", "기대하", "기대해", "기대됩",
    "꾸준", "열심", "매일",
    # "섭취", "복용",
    "잘", "또", "더",
    "있습니", "있어요", "있는",
    "합니다", "해요", "하고",
    "같아요", "같습니", "듯",
    "아직", "정도", "조금", "많이", "너무",
}

# 완전한 뻔한 구문 패턴 (이 패턴과 유사하면 제거)
GENERIC_PHRASES = {
    # "또 주문", "또 구매", "또 시킬", "또 시켰",
    "잘 먹", "잘 받", "잘 왔", "잘 도착", "잘 섭취",
    "먹고 있", "먹어보", "먹어볼",
    "효과가 있", "효과를 기대", "효과는 아직", "효과 좋",
    "효과가 뒤", "효과가 나",
    "피부가 좋아", "피부에 좋",
    "좋아지는거 같", "좋아진 것 같", "좋아진거 같",
    "좋겠어요", "좋겠네요", 
    "모르겠", "모르겠어", "아직 모르",
    "열심히 먹", "열심히 머",
    "꾸준히 먹", "꾸준히 복용", "꾸준히 잘", "꾸준히 섭취",
    "계속 먹", "계속 복용",
    "선물로", "선물 했", "선물해",
    "다시 구매", "다시 주문",
    # "좋다고 해서", "좋다길래",
    "먹어보려", "먹어볼려", "먹을려",
    # "마음으로 구매", "마음으로 주문",
}

# --- 테마 사전 (POS 보조 + 키워드 매칭) ---
THEME_KEYWORDS = {
    "효과·변화": {"탄력", "윤곽", "주름", "생기", "혈색", "환하", "맑",
                "보들", "부드러", "촉촉", "건조", "푸석", "모공", "각질",
                "달라", "젊어", "재생", "클리어", "피부결", "광채"},
    "맛·식감": {"자두", "키위", "복숭아", "달달", "상큼", "쫀득", "탱글", "젤리",
              "새콤", "거부감"},
    "패키징·배송": {"케이스", "상자", "언박싱", "고급지", "이쁘", "예쁘", "보라색",
                 "소포장"},
    "가격·가성비": {"비싸", "저렴", "부담", "아쉬"},
    "재구매·추천": {"지인", "소개"},
}


def _is_generic_phrase(phrase):
    """구(phrase)가 뻔한 표현인지 판별 (패턴 매칭 + 비율 기반)."""
    # 1) 뻔한 구문 패턴에 직접 매칭
    for pattern in GENERIC_PHRASES:
        if pattern in phrase:
            return True

    # 2) 단어별 generic 비율 체크 — 과반수가 generic이면 뻔한 표현
    words = phrase.split()
    if not words:
        return True
    generic_count = sum(
        1 for w in words if any(g in w for g in GENERIC_STEMS)
    )
    ratio = generic_count / len(words)
    if ratio >= 0.6:
        return True

    # 3) 너무 짧은 표현 (2어절 이하)이면서 구체적 단어가 없으면 제거
    if len(words) <= 2:
        has_specific = any(
            kw in phrase
            for keywords in THEME_KEYWORDS.values()
            for kw in keywords
        )
        if not has_specific:
            return True

    return False


def _classify_theme(phrase):
    """구(phrase)를 테마로 자동 분류. 해당하는 모든 테마 반환."""
    themes = []
    for theme, keywords in THEME_KEYWORDS.items():
        if any(kw in phrase for kw in keywords):
            themes.append(theme)
    return themes if themes else ["기타"]


def _compute_phrase_idf(all_review_phrases):
    """각 구(phrase)의 IDF(역문서빈도)를 계산.

    많은 리뷰에서 반복되는 표현 → IDF 낮음 (뻔함)
    소수 리뷰에서만 등장하는 표현 → IDF 높음 (특별함)
    """
    import math
    n_docs = len(all_review_phrases)
    phrase_doc_count = Counter()
    for phrases in all_review_phrases:
        for p in set(phrases):
            phrase_doc_count[p] += 1

    idf = {}
    for phrase, doc_count in phrase_doc_count.items():
        idf[phrase] = math.log(n_docs / doc_count) + 1
    return idf


def _dedupe_phrases(phrase_items, similarity_threshold=0.7):
    """유사 표현 중복 제거 (글자 겹침 비율 기반). score가 높은 것 우선."""
    if not phrase_items:
        return phrase_items
    kept = []
    for item in phrase_items:
        p = item["phrase"]
        p_chars = set(p.replace(" ", ""))
        is_dup = False
        for existing in kept:
            e_chars = set(existing["phrase"].replace(" ", ""))
            overlap = len(p_chars & e_chars)
            smaller = min(len(p_chars), len(e_chars))
            if smaller > 0 and overlap / smaller >= similarity_threshold:
                is_dup = True
                break
        if not is_dup:
            kept.append(item)
    return kept


def smart_phrase_analysis(df, top_n_per_theme=5):
    """테마별 + IDF 희귀성 기반 스마트 구(phrase) 분석.

    1. Generic Stoplist로 뻔한 표현 필터링
    2. IDF로 희귀성 스코어링
    3. 유사 표현 중복 제거
    4. 테마별 자동 분류 후 각 테마 내 상위 표현 추출
    """
    per_review_phrases = []
    for content in df["content"]:
        phrases = extract_phrases(content)
        filtered = [p for p in phrases if not _is_generic_phrase(p)]
        per_review_phrases.append(filtered)

    all_phrases_flat = [p for phrases in per_review_phrases for p in phrases]
    if not all_phrases_flat:
        print("[경고] 추출된 특별한 표현이 없습니다.")
        return {}

    idf = _compute_phrase_idf(per_review_phrases)

    themed = {}
    for phrase in set(all_phrases_flat):
        themes = _classify_theme(phrase)
        score = idf.get(phrase, 1.0)
        for theme in themes:
            if theme not in themed:
                themed[theme] = []
            themed[theme].append({"phrase": phrase, "score": round(score, 2)})

    for theme in themed:
        themed[theme].sort(key=lambda x: x["score"], reverse=True)
        themed[theme] = _dedupe_phrases(themed[theme])
        themed[theme] = themed[theme][:top_n_per_theme]

    theme_order = ["효과·변화", "맛·식감", "패키징·배송", "가격·가성비", "재구매·추천", "기타"]

    print(f"\n{'='*50}")
    print("  오늘의 특별한 표현 (테마별)")
    print(f"{'='*50}")

    result_df_rows = []
    for theme in theme_order:
        if theme not in themed:
            continue
        items = themed[theme]
        print(f"\n  [ {theme} ]")
        for item in items:
            stars = "★" * min(int(item["score"]), 5)
            print(f"    {stars:5s} {item['phrase']}")
            result_df_rows.append({
                "theme": theme,
                "phrase": item["phrase"],
                "rarity_score": item["score"],
            })

    return pd.DataFrame(result_df_rows)


def smart_sentiment_phrases(df, top_n_per_theme=3):
    """감정 x 테마 매트릭스로 소구점/Pain Point를 분류."""
    results = {}

    for sentiment in df["감정 분석"].unique():
        subset = df[df["감정 분석"] == sentiment]
        per_review = []
        for content in subset["content"]:
            phrases = extract_phrases(content)
            filtered = [p for p in phrases if not _is_generic_phrase(p)]
            per_review.append(filtered)

        all_flat = [p for phrases in per_review for p in phrases]
        if not all_flat:
            continue

        idf = _compute_phrase_idf(per_review)

        themed = {}
        for phrase in set(all_flat):
            themes = _classify_theme(phrase)
            score = idf.get(phrase, 1.0)
            for theme in themes:
                if theme not in themed:
                    themed[theme] = []
                themed[theme].append({"phrase": phrase, "score": round(score, 2)})

        for theme in themed:
            themed[theme].sort(key=lambda x: x["score"], reverse=True)
            themed[theme] = _dedupe_phrases(themed[theme])
            themed[theme] = themed[theme][:top_n_per_theme]

        label = "소구점" if sentiment == "긍정" else "Pain Point"
        print(f"\n  --- {sentiment} 리뷰 ({label}, {len(subset)}건) ---")

        for theme, items in themed.items():
            print(f"    [ {theme} ]")
            for item in items:
                print(f"      ★ {item['phrase']}")

        results[sentiment] = themed

    return results


def extract_review_phrases(df):
    """리뷰 DataFrame에서 어구를 추출하고 generic 필터를 적용합니다.

    Returns:
        list[str]: 중복 제거된 어구 리스트
    """
    phrases = []
    for content in df["content"].dropna():
        extracted = extract_phrases(content)
        filtered = [p for p in extracted if not _is_generic_phrase(p)]
        phrases.extend(filtered)
    return list(set(phrases))


def daily_unusual_keywords(today_df, historical_df, top_n=10, reviews_corpus_path: Path | None = None):
    """과거 리뷰 전체의 IDF로 오늘 유독 두드러지는 키워드를 탐지합니다.

    score = (오늘 빈도 / 오늘 리뷰 수) x (과거 IDF)
    높은 score = 과거에 드물었는데 오늘 많이 나오는 키워드
    """
    import math

    # 트렌드 감도를 높이기 위해 IDF를 거듭제곱으로 강화합니다.
    # (요청값: power=4.0)
    IDF_POWER = 4.0

    # 오늘에서 추출되는 키워드만 대상으로 doc_freq를 계산(성능 최적화)
    today_keywords: list[str] = []
    if today_df is not None and not today_df.empty and "content" in today_df.columns:
        for content in today_df["content"].dropna():
            today_keywords.extend(extract_keywords_cached(str(content)))
    _save_keyword_cache()

    today_tf = Counter(today_keywords)
    if not today_tf:
        return pd.DataFrame()

    # 오늘 리뷰 토큰이 이미 corpus에 append된 상태일 수 있으므로,
    # IDF 계산에서는 "오늘 리뷰에 해당하는 doc_id"를 제외합니다.
    exclude_doc_ids: set[str] = set()
    if today_df is not None and not today_df.empty:
        for col in ("review_id", "id"):
            if col in today_df.columns:
                vals = today_df[col].dropna().astype(str).map(str.strip)
                exclude_doc_ids.update(v for v in vals.tolist() if v)

    # 누적 corpus 기반 IDF 계산
    try:
        from src.tfidf_corpus import REVIEWS_CORPUS_PATH

        rpath = reviews_corpus_path or REVIEWS_CORPUS_PATH
        if not rpath.exists():
            raise FileNotFoundError(str(rpath))

        corpus_df = pd.read_parquet(rpath)
        if corpus_df.empty or "doc_id" not in corpus_df.columns or "tokens" not in corpus_df.columns:
            raise ValueError("reviews corpus parquet 스키마 불일치")

        corpus_df["doc_id"] = corpus_df["doc_id"].astype(str).map(str.strip)
        if exclude_doc_ids:
            corpus_df = corpus_df[~corpus_df["doc_id"].isin(exclude_doc_ids)]

        n_hist = len(corpus_df)
        if n_hist == 0:
            raise ValueError("corpus empty after exclusion")

        target_kws = set(today_tf.keys())
        doc_freq = Counter()
        for toks in corpus_df["tokens"].dropna().astype(str).tolist():
            # tokens 컬럼은 " "로 join된 형태
            doc_tokens = set(toks.split())
            # corpus 전체를 세지 않고 오늘 키워드 집합만 교집합
            for kw in doc_tokens.intersection(target_kws):
                doc_freq[kw] += 1

        max_idf_base = math.log(n_hist + 1) + 1

        n_today = max(len(today_df), 1) if today_df is not None else 1
        scores = []
        for kw, count in today_tf.items():
            if kw in GENERIC_KEYWORDS:
                continue
            tf_norm = count / n_today
            df_count = doc_freq.get(kw, 0)
            kw_idf_base = math.log(n_hist / df_count) + 1 if df_count else max_idf_base
            kw_multiplier = kw_idf_base ** IDF_POWER
            score = tf_norm * kw_multiplier
            scores.append(
                {
                    "keyword": kw,
                    "score": round(score, 4),
                    "today_count": count,
                    # Team 표시용: 강화된 multiplier 값
                    "idf": round(kw_multiplier, 2),
                }
            )

        scores.sort(key=lambda x: x["score"], reverse=True)
        result_df = pd.DataFrame(scores[:top_n])

    except Exception:
        # corpus가 없거나 파싱이 실패하면, 기존 historical_df 기반 로직으로 폴백
        hist_doc_keywords = []
        for content in historical_df["content"].dropna():
            kws = extract_keywords_cached(str(content))
            hist_doc_keywords.append(set(kws))

        n_hist = len(hist_doc_keywords)
        if n_hist == 0:
            return pd.DataFrame()

        doc_freq = Counter()
        for doc_kws in hist_doc_keywords:
            for kw in doc_kws:
                doc_freq[kw] += 1

        max_idf_base = math.log(n_hist + 1) + 1

        scores = []
        n_today = max(len(today_df), 1) if today_df is not None else 1
        for kw, count in today_tf.items():
            if kw in GENERIC_KEYWORDS:
                continue
            tf_norm = count / n_today
            df_count = doc_freq.get(kw, 0)
            kw_idf_base = math.log(n_hist / df_count) + 1 if df_count else max_idf_base
            kw_multiplier = kw_idf_base ** IDF_POWER
            score = tf_norm * kw_multiplier
            scores.append(
                {
                    "keyword": kw,
                    "score": round(score, 4),
                    "today_count": count,
                    "idf": round(kw_multiplier, 2),
                }
            )

        scores.sort(key=lambda x: x["score"], reverse=True)
        result_df = pd.DataFrame(scores[:top_n])

    if not result_df.empty:
        print(f"\n[ 일간 특이 키워드 TOP {top_n} ]")
        for _, row in result_df.iterrows():
            bar = "█" * int(row["score"] * 20)
            print(
                f"  {row['keyword']:10s} score={row['score']:.3f} "
                f"(오늘 {row['today_count']}회, IDF={row['idf']}) {bar}"
            )

    return result_df


def _safe_wordcloud_filename_stem(label: str, max_stem: int = 72) -> str:
    """감정 라벨이 긴 API 에러 문자열 등일 때 파일명이 ENAMETOOLONG 나지 않게.

    시트 `감정 분석`에 OpenAI 401 본문이 그대로 들어간 경우 등.
    """
    raw = str(label).strip() or "empty"
    suspicious = (
        len(raw) > max_stem
        or "Error code:" in raw
        or "sk-proj-" in raw
        or "openai.com" in raw.lower()
        or "invalid_request_error" in raw
        or "Incorrect API key" in raw
    )
    if suspicious:
        h = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:12]
        return f"hash_{h}"
    safe = re.sub(r"[^\w\-가-힣]+", "_", raw, flags=re.UNICODE)
    safe = safe.strip("_")[:max_stem] or "sentiment"
    return safe


def _truncate_title(title: str, max_len: int = 80) -> str:
    t = str(title).replace("\n", " ")
    return t if len(t) <= max_len else t[: max_len - 3] + "..."


def _clamp_png_filename(filename: str, max_component: int = 180) -> str:
    """Linux 등에서 파일명 구성요소 길이 제한(ENAMETOOLONG) 방지.

    호출부에서 긴 감정 라벨을 그대로 쓰는 옛 코드가 있어도 여기서 막음.
    """
    name = os.path.basename(str(filename).strip().replace("\\", "/")) or "wordcloud.png"
    if not name.lower().endswith(".png"):
        name = f"{name}.png"
    if len(name) <= max_component:
        return name
    h = hashlib.sha256(name.encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"wc_{h}.png"


def generate_wordcloud(df, filename="wordcloud_all.png", title="전체 리뷰"):
    """WordCloud 생성 및 저장."""
    filename = _clamp_png_filename(filename)
    all_keywords = []
    for content in df["content"]:
        all_keywords.extend(extract_keywords(content))

    if not all_keywords:
        print(f"[경고] '{title}' - 추출된 키워드가 없어 워드클라우드를 생성할 수 없습니다.")
        return None

    text = " ".join(all_keywords)
    wc = WordCloud(
        font_path=FONT_PATH,
        width=800,
        height=400,
        background_color="white",
        max_words=100,
        colormap="viridis",
    ).generate(text)

    path = OUTPUT_DIR / filename
    wc.to_file(str(path))

    plt.figure(figsize=(12, 6))
    plt.imshow(wc, interpolation="bilinear")
    plt.axis("off")
    plt.title(_truncate_title(title), fontsize=16)
    plt.tight_layout()
    plt.savefig(str(path), dpi=150, bbox_inches="tight")
    plt.close()

    print(f"  WordCloud 저장: {path}")
    return path


def run_analysis(df, corpus_brand_id: str | None = None):
    """전체 NLP 분석 파이프라인 실행.

    Args:
        df: 분석 대상 DataFrame (날짜 필터링 + 전처리 완료)
        corpus_brand_id: 누적 리뷰 코퍼스(TF-IDF·IDF) 브랜드 구분 (멀티 브랜드 시)
    """
    print("=" * 50)
    print("  Phase 3: NLP 분석")
    print("=" * 50)

    freq_df = frequency_analysis(df)
    tfidf_df = tfidf_analysis(df, corpus_brand_id=corpus_brand_id)
    sent_kw = sentiment_keywords(df)

    smart_df = smart_phrase_analysis(df)
    smart_sent = smart_sentiment_phrases(df)

    print("\n[ WordCloud 생성 ]")
    generate_wordcloud(df, "wordcloud_all.png", "전체 리뷰 키워드")

    for sentiment in df["감정 분석"].unique():
        subset = df[df["감정 분석"] == sentiment]
        if len(subset) >= 3:
            stem = _safe_wordcloud_filename_stem(sentiment)
            generate_wordcloud(
                subset,
                f"wordcloud_{stem}.png",
                f"{_truncate_title(sentiment)} 리뷰 키워드",
            )

    return {
        "frequency": freq_df,
        "tfidf": tfidf_df,
        "sentiment_keywords": sent_kw,
        "smart_phrases": smart_df,
        "smart_sentiment_phrases": smart_sent,
    }
