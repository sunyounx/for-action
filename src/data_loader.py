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

    before = len(df)
    mask = df["date"].dt.normalize() == target_date
    filtered = df[mask].reset_index(drop=True)
    print(f"[날짜 필터] {target_date.strftime('%Y-%m-%d')} 기준: {before}건 → {len(filtered)}건")

    if len(filtered) == 0:
        print(f"[경고] {target_date.strftime('%Y-%m-%d')} 리뷰가 0건입니다.")

    return filtered


def load_data(source="csv", **kwargs):
    """데이터를 로드하고 검증 및 타입 변환까지 수행하는 통합 함수.

    Args:
        source: "csv" 또는 "sheets"
        **kwargs: load_from_csv 또는 load_from_sheets에 전달할 인자

    Returns:
        처리된 DataFrame (또는 sheets 전체 탭 로드 시 dict)
    """
    if source == "csv":
        df = load_from_csv(**kwargs)
    elif source == "sheets":
        result = load_from_sheets(**kwargs)
        if isinstance(result, dict):
            return {name: convert_dtypes(df) for name, df in result.items()}
        df = result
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
