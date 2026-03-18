import re
import pandas as pd

MIN_CONTENT_LENGTH = 5

# Sheets 등에서 오는 phrase 태그 제거 (data-phrase-id, data-is-negative)
_HTML_PHRASE_OPEN = re.compile(r"<b\s+[^>]*data-phrase-id=[^>]*>", re.IGNORECASE)
_HTML_PHRASE_CLOSE = re.compile(r"</b>", re.IGNORECASE)


def strip_phrase_html(text):
    """<b data-phrase-id=... data-is-negative=...>텍스트</b> → 텍스트만 추출."""
    if not isinstance(text, str):
        return text
    text = _HTML_PHRASE_OPEN.sub("", text)
    text = _HTML_PHRASE_CLOSE.sub("", text)
    return text.strip()


def clean_text(text):
    """반복 특수문자/이모티콘 정리. phrase HTML 태그 제거. 내용 자체는 유지."""
    if not isinstance(text, str):
        return ""
    text = strip_phrase_html(text)
    text = re.sub(r"([~!?.])\1{2,}", r"\1", text)
    text = re.sub(r"[ㅋㅎㅠㅜ]{3,}", lambda m: m.group(0)[0], text)
    text = re.sub(r"[\^]{2,}", "", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def preprocess(df):
    """DataFrame 전처리. 원문 보존 + 최소 정제."""
    df = df.copy()

    df["content_original"] = df["content"]

    df["content"] = df["content"].apply(clean_text)

    before = len(df)
    df = df[df["content"].str.len() >= MIN_CONTENT_LENGTH].reset_index(drop=True)
    removed = before - len(df)

    if removed:
        print(f"[전처리] {removed}건 제거됨 (내용 {MIN_CONTENT_LENGTH}자 미만)")

    print(f"[전처리] 정제 완료: {len(df)}건 유지")
    return df
