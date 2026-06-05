import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
from google.oauth2.credentials import Credentials as OAuthCredentials
from google.auth.transport.requests import Request
from gspread.utils import extract_id_from_url

from src.config import (
    BASE_DIR,
    GOOGLE_CREDENTIALS_PATH,
    GOOGLE_OAUTH_CLIENT_ID,
    GOOGLE_OAUTH_CLIENT_SECRET,
    GOOGLE_OAUTH_REFRESH_TOKEN,
    GOOGLE_OAUTH_SCOPES,
    GOOGLE_OAUTH_TOKEN_URI,
    GOOGLE_SHEETS_URL,
    GOOGLE_SHEETS_WORKSHEET,
    REQUIRED_COLUMNS,
    SAMPLE_CSV_PATH,
)

DATA_DIR = BASE_DIR / "data"
REVIEWS_CACHE_PATH = DATA_DIR / "reviews_cache.parquet"
REVIEWS_META_PATH = DATA_DIR / "reviews_meta.json"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]


def get_gspread_client(
    auth_method: str | None = None,
    *,
    log_url: str | None = None,
) -> gspread.Client:
    """OAuth 또는 서비스 계정으로 gspread Client를 반환합니다 (`load_from_sheets`와 동일 규칙).

    Args:
        auth_method: "oauth" | "service_account" | None. None이면 refresh_token 있으면 OAuth.
        log_url: 지정 시 `_log_google_sheets_actor`에 전달할 스프레드시트 URL.
    """
    auth_method = (auth_method or "").strip().lower()
    if not auth_method:
        auth_method = "oauth" if GOOGLE_OAUTH_REFRESH_TOKEN else "service_account"

    if auth_method == "oauth":
        if not GOOGLE_OAUTH_REFRESH_TOKEN or not GOOGLE_OAUTH_CLIENT_ID or not GOOGLE_OAUTH_CLIENT_SECRET:
            raise ValueError("OAuth auth_method='oauth'인데 GOOGLE_OAUTH_* 값이 .env에 없습니다.")

        oauth_creds = OAuthCredentials(
            token=None,
            refresh_token=GOOGLE_OAUTH_REFRESH_TOKEN,
            token_uri=GOOGLE_OAUTH_TOKEN_URI,
            client_id=GOOGLE_OAUTH_CLIENT_ID,
            client_secret=GOOGLE_OAUTH_CLIENT_SECRET,
            scopes=GOOGLE_OAUTH_SCOPES or None,
        )
        oauth_creds.refresh(Request())
        client = gspread.authorize(oauth_creds)
        if log_url:
            _log_google_sheets_actor("oauth", url=log_url, oauth_creds=oauth_creds)
    else:
        cred_path = BASE_DIR / GOOGLE_CREDENTIALS_PATH
        if not cred_path.exists():
            raise FileNotFoundError(f"서비스 계정 키 파일을 찾을 수 없습니다: {cred_path}")

        credentials = Credentials.from_service_account_file(str(cred_path), scopes=SCOPES)
        client = gspread.authorize(credentials)
        if log_url:
            _log_google_sheets_actor("service_account", url=log_url, service_account_path=cred_path)
    return client


def _log_google_sheets_actor(
    auth_kind: str,
    *,
    url: str,
    oauth_creds: OAuthCredentials | None = None,
    service_account_path: Path | None = None,
) -> None:
    """워크플로에서 시트 접근 주체를 로그합니다( URL 전체는 출력하지 않음 )."""
    try:
        sid = extract_id_from_url(url)
        short_id = f"{sid[:8]}…" if len(sid) > 8 else sid
    except Exception:
        short_id = "(ID 파싱 실패)"
    print(f"  [Sheets] 대상 스프레드시트 ID: {short_id}")

    if auth_kind == "oauth" and oauth_creds and oauth_creds.token:
        # 1) userinfo (요청: 어떤 계정인지 확인). scope 구성에 따라 실패할 수 있어 best-effort.
        try:
            req = urllib.request.Request(
                "https://www.googleapis.com/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {oauth_creds.token}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            email = data.get("email") or "(알 수 없음)"
            print(f"  [OAuth 계정] {email}")
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            print(
                f"  [OAuth 계정] userinfo 조회 HTTP {e.code} {body or e.reason}"
            )
        except Exception as e:
            print(f"  [OAuth 계정] userinfo 조회 실패 {str(e).splitlines()[0][:120]}")

        # 2) Drive about (추가 진단용: 기존 유지)
        try:
            req = urllib.request.Request(
                "https://www.googleapis.com/drive/v3/about?fields=user",
                headers={"Authorization": f"Bearer {oauth_creds.token}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            user = data.get("user") or {}
            email = user.get("emailAddress") or user.get("permissionId") or "(알 수 없음)"
            print(f"  [Sheets] 인증 주체: OAuth (Drive about) → {email}")
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            print(f"  [Sheets] 인증 주체: OAuth (Drive about HTTP {e.code}) {body or e.reason}")
        except Exception as e:
            print(f"  [Sheets] 인증 주체: OAuth (Drive about 실패) {str(e).splitlines()[0][:120]}")
    elif service_account_path is not None and service_account_path.exists():
        try:
            with open(service_account_path, encoding="utf-8") as f:
                meta = json.load(f)
            email = meta.get("client_email") or "(client_email 없음)"
            print(f"  [Sheets] 인증 주체: 서비스 계정 → {email}")
        except Exception as e:
            print(
                f"  [Sheets] 인증 주체: 서비스 계정 (JSON 읽기 실패) {str(e).splitlines()[0][:120]}"
            )
    else:
        print("  [Sheets] 인증 주체: (로그 불가)")


# 다른 디비전 시트: review → content, Date_ → date 등 별칭 정규화
_REVIEW_TEXT_ALIASES = ("review", "review_text", "review_content", "리뷰", "본문")
_EMOTION_ALIASES = ("review_emotion", "emotion", "sentiment", "감정")


def normalize_review_sheet_columns(df: pd.DataFrame) -> pd.DataFrame:
    """컬럼명이 표준(REQUIRED_COLUMNS)과 다를 때 표준 이름으로 맞추고, 없는 필수 컬럼은 기본값으로 채웁니다.

    지원 예: product_id, product_name, review, review_emotion, Date_
    → content, product_name, … 감정 분석, date
    """
    if df is None or df.empty:
        return df
    out = df.copy()
    out.columns = [str(c).strip() for c in out.columns]

    def _rename_if_needed(canonical: str, aliases: tuple[str, ...]) -> None:
        if canonical in out.columns:
            return
        lower_map = {str(c).strip().lower(): c for c in out.columns}
        for alt in aliases:
            if alt in out.columns:
                out.rename(columns={alt: canonical}, inplace=True)
                print(f"  [컬럼 정규화] {alt!r} → {canonical!r}")
                return
            src = lower_map.get(alt.lower().strip())
            if src is not None:
                out.rename(columns={src: canonical}, inplace=True)
                print(f"  [컬럼 정규화] {src!r} → {canonical!r}")
                return

    _rename_if_needed("content", _REVIEW_TEXT_ALIASES)
    # Date_ 등 대소문자 혼합 헤더
    _rename_if_needed("date", ("Date_", "DATE", "날짜", "작성일", "review_date"))
    _rename_if_needed("감정 분석", _EMOTION_ALIASES)

    for col in REQUIRED_COLUMNS:
        if col in out.columns:
            continue
        if col in ("id", "review_id"):
            continue
        if col in ("date", "created_at"):
            out[col] = pd.NaT
        elif col == "감정 분석":
            out[col] = "미분류"
        else:
            out[col] = ""

    if "id" not in out.columns or "review_id" not in out.columns:
        # MENOKIN 등 review_id 컬럼 없음: 행 단위 deterministic id (corpus dedupe·일간 분리 안정화)
        def _stable_row_id(i: int) -> str:
            r = out.iloc[i]
            key = "|".join(
                [
                    str(r.get("product_id", "") or ""),
                    str(r.get("content", "") or "")[:4000],
                    str(r.get("date", "") or ""),
                    str(r.get("product_name", "") or ""),
                    str(r.get("감정 분석", "") or ""),
                ]
            ).encode("utf-8")
            return "rev_" + hashlib.sha256(key).hexdigest()[:32]

        stable = [_stable_row_id(i) for i in range(len(out))]
        if "id" not in out.columns:
            out["id"] = stable
        if "review_id" not in out.columns:
            out["review_id"] = stable

    return out


def load_from_csv(path=None, encoding="utf-8-sig"):
    """로컬 CSV 파일에서 데이터를 로드합니다."""
    path = path or SAMPLE_CSV_PATH
    df = pd.read_csv(path, encoding=encoding)
    return df


def load_from_sheets(url=None, worksheet_name=None, auth_method: str | None = None):
    """Google Sheets에서 데이터를 로드합니다.

    Args:
        url: 스프레드시트 URL. 미지정 시 .env의 GOOGLE_SHEETS_URL 사용.
        worksheet_name: 워크시트(탭) 이름. 미지정 시 .env 값 또는 첫 번째 시트.
        auth_method: "oauth" | "service_account" | None. None이면 GOOGLE_OAUTH_REFRESH_TOKEN
            이 있으면 OAuth, 없으면 서비스 계정.

    Returns:
        단일 워크시트 지정 시 DataFrame, 미지정 시 {시트명: DataFrame} dict.
    """
    url = url or GOOGLE_SHEETS_URL
    worksheet_name = worksheet_name or GOOGLE_SHEETS_WORKSHEET

    if not url:
        raise ValueError("GOOGLE_SHEETS_URL이 설정되지 않았습니다. .env 파일을 확인하세요.")

    client = get_gspread_client(auth_method, log_url=url)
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


def _validate_or_raise(df) -> None:
    """검증 실패(필수 컬럼 누락/빈 데이터)면 즉시 명확한 예외를 던집니다.

    그냥 진행하면 preprocess/분석 단계에서 content·date·감정 분석 컬럼 접근 시
    더 늦고 모호한 KeyError가 발생하므로, 여기서 끊는 편이 안전합니다.
    """
    if not validate_dataframe(df):
        raise ValueError(
            "필수 컬럼 누락 또는 빈 데이터입니다. 시트/CSV 헤더(content·date·감정 분석 등)와 "
            "데이터 존재 여부를 확인하세요. (누락 목록은 위 [경고] 로그 참조)"
        )


def _parse_date_col(series: pd.Series) -> pd.Series:
    """2026. 3. 26 같은 한국식 날짜 포맷도 처리."""
    parsed = pd.to_datetime(series, errors="coerce")
    mask = parsed.isna() & series.notna() & (series.astype(str).str.strip() != "")
    if mask.any():
        normalized = (
            series[mask]
            .astype(str)
            .str.replace(r"\s+", "", regex=True)
            .str.rstrip(".")
            .str.replace(".", "-", regex=False)
        )
        parsed = parsed.copy()
        parsed.loc[mask] = pd.to_datetime(normalized, errors="coerce")

    # 최종 파싱 실패 건수 경고
    final_failed = parsed.isna() & series.notna() & (series.astype(str).str.strip() != "")
    if final_failed.any():
        n_failed = final_failed.sum()
        samples = series[final_failed].head(3).tolist()
        print(f"  [경고] 날짜 파싱 실패 {n_failed}건 (예: {samples})")

    return parsed


def convert_dtypes(df):
    """DataFrame의 데이터 타입을 변환합니다."""
    df = df.copy()

    if "date" in df.columns:
        df["date"] = _parse_date_col(df["date"])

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


def _reviews_cache_paths(cache_key: str | None = None):
    """멀티 브랜드 시 cache_key마다 별도 Parquet/메타."""
    if cache_key:
        return (
            DATA_DIR / f"reviews_cache_{cache_key}.parquet",
            DATA_DIR / f"reviews_meta_{cache_key}.json",
        )
    return REVIEWS_CACHE_PATH, REVIEWS_META_PATH


def _load_reviews_cache(cache_key: str | None = None):
    """리뷰 캐시를 DB에서 로드합니다. 없으면 None."""
    import pickle as _pickle
    from src import db
    ck = cache_key or "__default__"
    try:
        cols, rows = db.execute(
            "SELECT data, updated_at, row_count FROM reviews_cache WHERE cache_key = %s",
            (ck,), fetch=True,
        )
        if not rows or rows[0][0] is None:
            return None, None
        blob, updated_at, row_count = rows[0]
        df = _pickle.loads(bytes(blob))
        meta = {"updated_at": updated_at, "row_count": row_count}
        return df, meta
    except Exception as e:
        print(f"  [캐시] 로드 실패 (cache_key={ck}): {e}")
        try:
            db.execute(
                "DELETE FROM reviews_cache WHERE cache_key = %s", (ck,)
            )
            print("  [캐시] 깨진 캐시 삭제 완료")
        except Exception:
            pass
        return None, None


def _save_reviews_cache(df, cache_key: str | None = None):
    """리뷰를 DB 캐시에 저장합니다."""
    import pickle as _pickle
    from src import db
    ck = cache_key or "__default__"
    blob = _pickle.dumps(df)
    updated_at = datetime.now().strftime("%Y-%m-%d")
    row_count = len(df)
    db.execute(
        """INSERT INTO reviews_cache (cache_key, updated_at, row_count, data)
           VALUES (%s, %s, %s, %s)
           ON CONFLICT (cache_key) DO UPDATE SET
               updated_at = EXCLUDED.updated_at,
               row_count = EXCLUDED.row_count,
               data = EXCLUDED.data""",
        (ck, updated_at, row_count, blob),
    )


def load_data(source="csv", force_refresh=False, cache_key: str | None = None, **kwargs):
    """데이터를 로드하고 검증 및 타입 변환까지 수행하는 통합 함수.

    Args:
        source: "csv" 또는 "sheets"
        force_refresh: True면 sheets 캐시 무시하고 API에서 새로 받음
        cache_key: 멀티 브랜드 시 브랜드별 시트 캐시 파일 분리 (예: older, menokin)
        **kwargs: load_from_csv 또는 load_from_sheets에 전달할 인자

    Returns:
        처리된 DataFrame (또는 sheets 전체 탭 로드 시 dict)
    """
    if source == "csv":
        csv_kwargs = {k: v for k, v in kwargs.items() if k in ("path", "encoding")}
        df = load_from_csv(**csv_kwargs)
    elif source == "sheets":
        today = datetime.now().strftime("%Y-%m-%d")
        cache_parquet, _ = _reviews_cache_paths(cache_key)
        if not force_refresh:
            cached_df, meta = _load_reviews_cache(cache_key)
            if cached_df is not None and meta and meta.get("updated_at") == today:
                print(f"  [캐시] 리뷰 {meta.get('row_count', len(cached_df))}건 (갱신: {today})")
                df = normalize_review_sheet_columns(cached_df)
                df = convert_dtypes(df)
                _validate_or_raise(df)
                return df

        result = load_from_sheets(**kwargs)
        if isinstance(result, dict):
            df = result[list(result.keys())[0]]  # 단일 시트 가정
        else:
            df = result
        df = normalize_review_sheet_columns(df)
        df = convert_dtypes(df)
        _validate_or_raise(df)
        _save_reviews_cache(df, cache_key)
        print(f"  [캐시 저장] 리뷰 {len(df)}건 → DB (key={cache_key or 'default'})")
    else:
        raise ValueError(f"지원하지 않는 소스: {source} ('csv' 또는 'sheets'를 사용하세요)")

    df = normalize_review_sheet_columns(df)
    _validate_or_raise(df)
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
