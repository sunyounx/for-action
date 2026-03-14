import os
from collections import Counter

import matplotlib
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import pandas as pd
from kiwipiepy import Kiwi
from sklearn.feature_extraction.text import TfidfVectorizer
from wordcloud import WordCloud

import platform

from src.config import OUTPUT_DIR

if platform.system() == "Windows":
    FONT_PATH = "C:/Windows/Fonts/malgun.ttf"
else:
    FONT_PATH = "/usr/share/fonts/truetype/nanum/NanumGothic.ttf"

if os.path.exists(FONT_PATH):
    fm.fontManager.addfont(FONT_PATH)
    matplotlib.rcParams["font.family"] = fm.FontProperties(fname=FONT_PATH).get_name()
matplotlib.rcParams["axes.unicode_minus"] = False

NOUN_TAGS = {"NNG", "NNP"}
ADJ_TAGS = {"VA"}
STOPWORDS = {"것", "거", "수", "때", "듯", "중", "번", "곳", "점", "게", "좀"}

kiwi = Kiwi()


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


def tfidf_analysis(df, top_n=20):
    """TF-IDF 분석. 각 리뷰를 문서로 취급."""
    tokenized = df["content"].apply(lambda x: " ".join(extract_keywords(x)))

    vectorizer = TfidfVectorizer()
    tfidf_matrix = vectorizer.fit_transform(tokenized)
    feature_names = vectorizer.get_feature_names_out()

    scores = tfidf_matrix.mean(axis=0).A1
    tfidf_df = pd.DataFrame({"keyword": feature_names, "tfidf_score": scores})
    tfidf_df = tfidf_df.sort_values("tfidf_score", ascending=False).head(top_n)
    tfidf_df = tfidf_df.reset_index(drop=True)

    print(f"\n[ TF-IDF TOP {top_n} ]")
    for _, row in tfidf_df.iterrows():
        bar = "█" * int(row["tfidf_score"] * 50)
        print(f"  {row['keyword']:10s} {row['tfidf_score']:.4f} {bar}")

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


def extract_phrases(text, min_words=2, max_words=5):
    """리뷰 원문에서 카피에 활용 가능한 절(clause) 단위 표현을 추출합니다.

    원문을 구두점/접속 기준으로 절 단위 분리 후,
    의미 있는 내용어(명사/형용사/동사)를 포함한 구만 반환합니다.
    """
    import re as _re
    clauses = _re.split(r"[.!?~,ㅋㅎㅠㅜ]+\s*|\s{2,}", text)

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


# --- 뻔한 표현 필터 (유한한 리스트, 관리 용이) ---
GENERIC_WORDS = {
    "좋아요", "좋습니다", "좋다", "좋아", "좋고",
    "맛있어요", "맛있습니다", "맛있다", "맛있고",
    "먹고", "먹어요", "먹습니다", "먹는",
    "배송", "빠르고", "빠르네요", "빨라요",
    "포장", "꼼꼼", "깔끔",
    "구매", "주문", "시켰어요", "샀어요",
    "추천", "만족", "감사",
    "잘받았어요", "잘먹고", "잘왔고",
}

# --- 테마 사전 (POS 보조 + 키워드 매칭) ---
THEME_KEYWORDS = {
    "효과·변화": {"피부", "탄력", "윤곽", "주름", "생기", "혈색", "환하", "맑", "보들",
                "촉촉", "건조", "푸석", "모공", "각질", "변화", "달라", "좋아지"},
    "맛·식감": {"자두", "키위", "복숭아", "맛", "달달", "상큼", "쫀득", "탱글", "젤리",
              "새콤", "거부감", "먹기"},
    "패키징·배송": {"케이스", "상자", "언박싱", "고급지", "이쁘", "예쁘", "보라색",
                 "휴대", "간편", "소포장"},
    "가격·가성비": {"가격", "비싸", "저렴", "부담", "아쉬", "양", "적"},
    "재구매·추천": {"재구매", "재주문", "또", "선물", "지인", "소개", "엄마"},
}


def _contains_generic_only(phrase):
    """구(phrase)가 뻔한 표현으로만 이루어져 있는지 확인."""
    words = phrase.split()
    for word in words:
        is_generic = any(g in word for g in GENERIC_WORDS)
        if not is_generic:
            return False
    return True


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


def smart_phrase_analysis(df, top_n_per_theme=5):
    """테마별 + IDF 희귀성 기반 스마트 구(phrase) 분석.

    1. Generic Stoplist로 뻔한 표현 필터링
    2. IDF로 희귀성 스코어링
    3. 테마별 자동 분류 후 각 테마 내 상위 표현 추출
    """
    per_review_phrases = []
    for content in df["content"]:
        phrases = extract_phrases(content)
        filtered = [p for p in phrases if not _contains_generic_only(p)]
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
            filtered = [p for p in phrases if not _contains_generic_only(p)]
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
            themed[theme] = themed[theme][:top_n_per_theme]

        label = "소구점" if sentiment == "긍정" else "Pain Point"
        print(f"\n  --- {sentiment} 리뷰 ({label}, {len(subset)}건) ---")

        for theme, items in themed.items():
            print(f"    [ {theme} ]")
            for item in items:
                print(f"      ★ {item['phrase']}")

        results[sentiment] = themed

    return results


def generate_wordcloud(df, filename="wordcloud_all.png", title="전체 리뷰"):
    """WordCloud 생성 및 저장."""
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
    plt.title(title, fontsize=16)
    plt.tight_layout()
    plt.savefig(str(path), dpi=150, bbox_inches="tight")
    plt.close()

    print(f"  WordCloud 저장: {path}")
    return path


def run_analysis(df):
    """전체 NLP 분석 파이프라인 실행."""
    print("=" * 50)
    print("  Phase 3: NLP 분석")
    print("=" * 50)

    freq_df = frequency_analysis(df)
    tfidf_df = tfidf_analysis(df)
    sent_kw = sentiment_keywords(df)

    smart_df = smart_phrase_analysis(df)
    smart_sent = smart_sentiment_phrases(df)

    print("\n[ WordCloud 생성 ]")
    generate_wordcloud(df, "wordcloud_all.png", "전체 리뷰 키워드")

    for sentiment in df["감정 분석"].unique():
        subset = df[df["감정 분석"] == sentiment]
        if len(subset) >= 3:
            safe_name = sentiment.replace(" ", "_")
            generate_wordcloud(
                subset,
                f"wordcloud_{safe_name}.png",
                f"{sentiment} 리뷰 키워드",
            )

    return {
        "frequency": freq_df,
        "tfidf": tfidf_df,
        "sentiment_keywords": sent_kw,
        "smart_phrases": smart_df,
        "smart_sentiment_phrases": smart_sent,
    }
