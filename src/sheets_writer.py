"""키워드 & 카피 인사이트 적재용 Google Sheets 쓰기 (멀티 브랜드 영역)."""

from __future__ import annotations

import pandas as pd
from gspread.utils import ValueInputOption

from src.data_loader import get_gspread_client

BRAND_COL_MAP = {
    "labs": "A",
    "menokin": "Q",
}
BRAND_END_COL = {
    "A": "C",
    "Q": "S",
}
START_ROW = 5
OUTPUT_SHEET_URL = "https://docs.google.com/spreadsheets/d/150wGgpIhoZgfHCdy0ACgofdj38TVG17trMnOUutidfg"
WORKSHEET_NAME = "키워드 & 카피 인사이트 적재"

SECTION_MAP = [
    ("핵심 키워드", "tfidf", "keyword"),
    ("오늘의 트렌드 키워드", "unusual_keywords", "keyword"),
    ("오늘의 인상적인 표현", "llm_expressions", "expression"),
    ("의미적 신규표현", "novel_expressions", "phrase"),
]


def _letter_to_col_index(letter: str) -> int:
    n = 0
    for ch in letter.strip().upper():
        n = 26 * n + (ord(ch) - ord("A") + 1)
    return n


def _next_append_row(worksheet, start_col_letter: str) -> int:
    """DATE 열(시작 열) 기준, START_ROW부터 마지막 값 다음 행 번호."""
    col_idx = _letter_to_col_index(start_col_letter)
    col_vals = worksheet.col_values(col_idx)
    while len(col_vals) < START_ROW:
        col_vals.append("")
    tail = col_vals[START_ROW - 1 :]
    last = len(tail)
    while last > 0 and not str(tail[last - 1]).strip():
        last -= 1
    return START_ROW + last


def _build_rows(date_str: str, results: dict) -> list[list[str]]:
    rows: list[list[str]] = []
    for section_name, result_key, field in SECTION_MAP:
        data = results.get(result_key)
        if data is None:
            continue
        if isinstance(data, pd.DataFrame):
            if data.empty:
                continue
            for _, r in data.head(10).iterrows():
                val = r[field] if field in r.index else ""
                if val is None or (isinstance(val, float) and pd.isna(val)):
                    val = ""
                rows.append([date_str, section_name, str(val)])
        elif isinstance(data, list):
            for item in data[:10]:
                if isinstance(item, dict):
                    val = item.get(field, "")
                else:
                    val = item
                rows.append([date_str, section_name, "" if val is None else str(val)])
    return rows


def append_daily_results(
    brand_id: str | None,
    results: dict,
    date_str: str,
    auth_method: str | None = None,
) -> bool:
    """인사이트 결과를 적재 시트의 브랜드별 열 블록에 이어서 씁니다. 쓰기 성공 시 True."""
    bid = (brand_id or "labs").strip().lower()
    if bid not in BRAND_COL_MAP:
        print(f"  [Sheets] 적재 스킵 — 지원 브랜드 id: {list(BRAND_COL_MAP)}")
        return False

    rows = _build_rows(date_str, results)
    if not rows:
        print("  [Sheets] 적재할 행 없음")
        return False

    start_col = BRAND_COL_MAP[bid]
    end_col = BRAND_END_COL[start_col]

    client = get_gspread_client(auth_method, log_url=OUTPUT_SHEET_URL)
    spreadsheet = client.open_by_url(OUTPUT_SHEET_URL)
    worksheet = spreadsheet.worksheet(WORKSHEET_NAME)

    next_row = _next_append_row(worksheet, start_col)
    end_row = next_row + len(rows) - 1
    range_name = f"{start_col}{next_row}:{end_col}{end_row}"

    worksheet.update(
        rows,
        range_name=range_name,
        value_input_option=ValueInputOption.user_entered,
    )
    return True
