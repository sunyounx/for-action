import json
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import gspread
from google.oauth2.service_account import Credentials

from src.config import (
    BASE_DIR,
    GOOGLE_CREDENTIALS_PATH,
    GOOGLE_SHEETS_URL,
    GOOGLE_SHEETS_WORKSHEET,
    REQUIRED_COLUMNS,
    SAMPLE_CSV_PATH,
)

DATA_DIR = BASE_DIR / "data"
REVIEWS_CACHE_PATH = DATA_DIR / "reviews_cache.parquet"
REVIEWS_META_PATH = DATA_DIR / "reviews_meta.json"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]


def load_from_csv(path=None, encoding="utf-8-sig"):
    """로컬 CSV 파일에서 데이터를 로드합니다."""
    path = path or SAMPLE_CSV_PATH
    df = pd.read_csv(path, encoding=encoding)
    return df


def load_from_sheets(url=None, worksheet_name=None):
    """Google Sheets에서 데이터를 로드합니다.

    Args:
        url: 스프레드시트 URL. 미지정 시 .env의 GOOGLE_SHEETS_URL 사용.
        worksheet_name: 워크시트(탭) 이름. 미지정 시 .env 값 또는 첫 번째 시트.

    Returns:
        단일 워크시트 지정 시 DataFrame, 미지정 시 {시트명: DataFrame} dict.
    """
    url = url or GOOGLE_SHEETS_URL
    worksheet_name = worksheet_name or GOOGLE_SHEETS_WORKSHEET

    if not url:
        raise ValueError("GOOGLE_SHEETS_URL이 설정되지 않았습니다. .env 파일을 확인하세요.")

    cred_path = BASE_DIR / GOOGLE_CREDENTIALS_PATH
    if not cred_path.exists():
        raise FileNotFoundError(f"서비스 계정 키 파일을 찾을 수 없습니다: {cred_path}")

    credentials = Credentials.from_service_account_file(str(cred_path), scopes=SCOPES)
    client = gspread.authorize(credentials)
    spreadsheet = client.open_by_url(url)

    def _ws_to_df(ws):
        rows = ws.get_all_values()
        if not rows:
            return pd.DataFrame()
        headers = rows[0]
        # 빈 헤더 열 제거
        valid_cols = [i for i, h in enumerate(headers) if h.strip()]
        df = pd.DataFrame(rows[1:], columns=headers)
        df = df.iloc[:, valid_cols]
        return df

    if worksheet_name:
        ws = spreadsheet.worksheet(worksheet_name)
        return _ws_to_df(ws)

    result = {}
    for ws in spreadsheet.worksheets():
        df = _ws_to_df(ws)
        if not df.empty:
            result[ws.title] = df
    return result


def validate_dataframe(df):
    """DataFrame이 필수 컬럼을 포함하는지 검증합니다."""
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        print(f"[경고] 누락된 컬럼: {missing}")
        print(f"[참고] 현재 컬럼: {list(df.columns)}")
        return False
    return True


def convert_dtypes(df):
    """DataFrame의 데이터 타입을 변환합니다."""
    df = df.copy()

    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"], errors="coerce")

    if "created_at" in df.columns:
        df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce", utc=True)

    for col in ["content", "product_name", "product_option", "감정 분석"]:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)

    return df


def filter_by_date(df, target_date=None, yesterday=False):
    """특정 날짜의 리뷰만 필터링합니다.

    Args:
        df: date 컬럼이 포함된 DataFrame
        target_date: 필터링할 날짜 (str 또는 datetime). 미지정 시 yesterday 플래그에 따라 결정.
        yesterday: True면 어제 날짜 기준 (기본 동작), False면 오늘 날짜.

    Returns:
        필터링된 DataFrame
    """
    if "date" not in df.columns:
        print("[경고] 'date' 컬럼이 없어 날짜 필터링을 건너뜁니다.")
        return df

    if target_date is None:
        target_date = pd.Timestamp.now().normalize()
        if yesterday:
            target_date -= pd.Timedelta(days=1)
    else:
        target_date = pd.Timestamp(target_date).normalize()

    # region agent log
    try:
        with open("debug-883035.log", "a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "sessionId": "883035",
                        "hypothesisId": "H2",
                        "location": "data_loader.py:filter_by_date",
                        "message": "computed_target_date",
                        "data": {
                            "yesterday_flag": yesterday,
                            "target_date_normalized": str(target_date),
                            "local_now": str(pd.Timestamp.now().normalize()),
                            "sample_unique_dates": df["date"].dt.normalize().dropna().astype(str).unique()[:5].tolist()
                            if "date" in df.columns
                            else [],
                        },
                        "timestamp": int(time.time() * 1000),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    except Exception:
        pass
    # endregion

    before = len(df)
    mask = df["date"].dt.normalize() == target_date
    filtered = df[mask].reset_index(drop=True)
    print(f"[날짜 필터] {target_date.strftime('%Y-%m-%d')} 기준: {before}건 → {len(filtered)}건")

    if len(filtered) == 0:
        print(f"[경고] {target_date.strftime('%Y-%m-%d')} 리뷰가 0건입니다.")

    return filtered


def _load_reviews_cache():
    """리뷰 캐시를 로드합니다. 없으면 None."""
    if not REVIEWS_CACHE_PATH.exists() or not REVIEWS_META_PATH.exists():
        return None, None
    try:
        df = pd.read_parquet(REVIEWS_CACHE_PATH)
        with open(REVIEWS_META_PATH, encoding="utf-8") as f:
            meta = json.load(f)
        return df, meta
    except Exception:
        return None, None


def _save_reviews_cache(df):
    """리뷰를 캐시에 저장합니다."""
    DATA_DIR.mkdir(exist_ok=True)
    df.to_parquet(REVIEWS_CACHE_PATH, index=False)
    meta = {
        "updated_at": datetime.now().strftime("%Y-%m-%d"),
        "row_count": len(df),
    }
    with open(REVIEWS_META_PATH, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def load_data(source="csv", force_refresh=False, **kwargs):
    """데이터를 로드하고 검증 및 타입 변환까지 수행하는 통합 함수.

    Args:
        source: "csv" 또는 "sheets"
        force_refresh: True면 sheets 캐시 무시하고 API에서 새로 받음
        **kwargs: load_from_csv 또는 load_from_sheets에 전달할 인자

    Returns:
        처리된 DataFrame (또는 sheets 전체 탭 로드 시 dict)
    """
    if source == "csv":
        df = load_from_csv(**kwargs)
    elif source == "sheets":
        today = datetime.now().strftime("%Y-%m-%d")
        if not force_refresh:
            cached_df, meta = _load_reviews_cache()
            if cached_df is not None and meta and meta.get("updated_at") == today:
                print(f"  [캐시] 리뷰 {meta.get('row_count', len(cached_df))}건 (갱신: {today})")
                df = convert_dtypes(cached_df)
                validate_dataframe(df)
                return df

        result = load_from_sheets(**kwargs)
        if isinstance(result, dict):
            df = result[list(result.keys())[0]]  # 단일 시트 가정
        else:
            df = result
        df = convert_dtypes(df)
        validate_dataframe(df)
        _save_reviews_cache(df)
        print(f"  [캐시 저장] 리뷰 {len(df)}건 → {REVIEWS_CACHE_PATH.name}")
    else:
        raise ValueError(f"지원하지 않는 소스: {source} ('csv' 또는 'sheets'를 사용하세요)")

    validate_dataframe(df)
    df = convert_dtypes(df)
    return df


def summarize(df):
    """DataFrame의 요약 정보를 출력합니다."""
    print(f"총 리뷰 수: {len(df)}")
    print(f"컬럼 수: {len(df.columns)}")
    print(f"컬럼 목록: {list(df.columns)}")
    print()

    if "감정 분석" in df.columns:
        print("[ 감정 분석 분포 ]")
        print(df["감정 분석"].value_counts().to_string())
        print()

    if "product_name" in df.columns:
        print("[ 상품별 리뷰 수 ]")
        print(df["product_name"].value_counts().to_string())
        print()

    if "date" in df.columns:
        print(f"[ 날짜 범위 ] {df['date'].min()} ~ {df['date'].max()}")
        print()

    if "content" in df.columns:
        empty = df["content"].eq("").sum()
        print(f"[ 리뷰 본문 ] 비어있는 리뷰: {empty}건 / 전체 {len(df)}건")
