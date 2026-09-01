"""Instagram Graph API Business Discovery - 경쟁사/인플루언서 게시물 수집."""

import io
import sys
if not isinstance(sys.stdout, io.TextIOWrapper) or sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True)

import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

from src.config import BASE_DIR, get_instagram_token, INSTAGRAM_USER_ID, INSTAGRAM_TARGETS

DATA_DIR = BASE_DIR / "data"
INSTA_CACHE_PATH = DATA_DIR / "insta_cache.parquet"
INSTA_CSV_PATH = DATA_DIR / "insta_cache.csv"
INSTA_MEDIA_DIR = DATA_DIR / "insta_media"

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"

# Business Discovery 지원 필드 (문서 기준 - media_product_type 등은 일부 환경에서 미지원)
MEDIA_FIELDS = "id,caption,media_url,permalink,like_count,comments_count,media_type,timestamp"


def _get_media_fields_with_children():
    """children(카루셀) 포함."""
    return f"{MEDIA_FIELDS},children{{id,media_url,media_type}}"


def fetch_business_discovery(target_username: str, limit: int = 25):
    """Business Discovery로 대상 계정 미디어를 가져옵니다.

    Args:
        target_username: 조회할 계정 username (비즈니스/크리에이터)
        limit: 미디어 개수 제한 (기본 25)

    Returns:
        list[dict]: 미디어 목록
    """
    access_token = get_instagram_token()
    if not access_token or not INSTAGRAM_USER_ID:
        raise ValueError("INSTAGRAM_ACCESS_TOKEN, INSTAGRAM_USER_ID가 .env에 설정되어야 합니다.")

    # children 제외하고 먼저 시도 (일부 환경에서 children 오류)
    media_fields = MEDIA_FIELDS
    fields = f"business_discovery.username({target_username}){{media.limit({limit}){{{media_fields}}}}}"
    url = f"{GRAPH_API_BASE}/{INSTAGRAM_USER_ID}"
    params = {
        "fields": fields,
        "access_token": access_token,
    }

    resp = requests.get(url, params=params, timeout=30)
    data = resp.json()

    if "error" in data:
        raise RuntimeError(f"Instagram API 오류: {data['error'].get('message', data['error'])}")

    bd = data.get("business_discovery", {})
    media_data = bd.get("media", {})
    media_list = media_data.get("data", [])

    # 페이지네이션
    while "paging" in media_data and "next" in media_data["paging"] and len(media_list) < limit:
        next_url = media_data["paging"]["next"]
        time.sleep(0.5)  # Rate limit
        next_resp = requests.get(next_url, timeout=30)
        media_data = next_resp.json()
        media_list.extend(media_data.get("data", []))

    return media_list[:limit]


def _extract_extension(url: str) -> str:
    """URL에서 확장자 추출."""
    path = url.split("?")[0]
    if ".jpg" in path or "jpg" in path.lower():
        return "jpg"
    if ".png" in path or "png" in path.lower():
        return "png"
    if ".mp4" in path or "mp4" in path.lower():
        return "mp4"
    return "jpg"


def _download_media(url: str, save_path: Path) -> bool:
    """media_url을 로컬에 저장."""
    try:
        r = requests.get(url, timeout=30, stream=True)
        r.raise_for_status()
        save_path.parent.mkdir(parents=True, exist_ok=True)
        with open(save_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                f.write(chunk)
        return True
    except Exception:
        return False


def _flatten_media(media: dict, account: str, download: bool = False) -> list[dict]:
    """미디어(카루셀 children 포함)를 평탄화하여 레코드 리스트로."""
    records = []
    media_id = media.get("id", "")
    caption = media.get("caption", "") or ""
    permalink = media.get("permalink", "") or ""
    like_count = media.get("like_count", 0)
    comments_count = media.get("comments_count", 0)
    media_type = media.get("media_type", "")
    media_product_type = media.get("media_product_type", "")
    timestamp = media.get("timestamp", "") or ""
    shortcode = media.get("shortcode", "") or ""
    media_url = media.get("media_url", "")
    thumbnail_url = media.get("thumbnail_url", "") or ""

    # 메인 미디어 (download=True일 때만 다운로드, 이미 있으면 스킵)
    local_path = ""
    if media_url:
        ext = _extract_extension(media_url)
        media_dir = INSTA_MEDIA_DIR / account
        save_path = media_dir / f"{media_id}.{ext}"
        if save_path.exists():
            local_path = str(save_path.relative_to(DATA_DIR))
        elif download and _download_media(media_url, save_path):
            local_path = str(save_path.relative_to(DATA_DIR))

    records.append({
        "account": account,
        "media_id": media_id,
        "caption": caption,
        "permalink": permalink,
        "media_url": media_url or "",
        "like_count": like_count,
        "comments_count": comments_count,
        "media_type": media_type,
        "media_product_type": media_product_type,
        "timestamp": timestamp,
        "shortcode": shortcode,
        "local_path": local_path,
        "thumbnail_url": thumbnail_url,
        "is_carousel_child": False,
    })

    # 카루셀 children (download=True일 때만 다운로드)
    for child in media.get("children", {}).get("data", []):
        child_id = child.get("id", "")
        child_url = child.get("media_url", "")
        child_local = ""
        if child_url:
            ext = _extract_extension(child_url)
            media_dir = INSTA_MEDIA_DIR / account
            save_path = media_dir / f"{child_id}.{ext}"
            if save_path.exists():
                child_local = str(save_path.relative_to(DATA_DIR))
            elif download and _download_media(child_url, save_path):
                child_local = str(save_path.relative_to(DATA_DIR))

        records.append({
            "account": account,
            "media_id": child_id,
            "caption": caption,  # 카루셀은 부모 caption 공유
            "permalink": permalink,
            "media_url": child_url or "",
            "like_count": like_count,
            "comments_count": comments_count,
            "media_type": child.get("media_type", ""),
            "media_product_type": child.get("media_product_type", ""),
            "timestamp": timestamp,
            "shortcode": child.get("shortcode", ""),
            "local_path": child_local,
            "thumbnail_url": child.get("thumbnail_url", "") or "",
            "is_carousel_child": True,
        })

    return records


def fetch_all_targets(targets: list[str] = None, limit_per_account: int = 25, download: bool = False) -> pd.DataFrame:
    """모든 대상 계정에서 미디어를 수집하여 DataFrame으로 반환."""
    targets = targets or INSTAGRAM_TARGETS
    if not targets:
        raise ValueError("INSTAGRAM_TARGETS가 .env에 설정되어야 합니다.")

    all_records = []
    for target in targets:
        target = target.strip()
        if not target:
            continue
        t0 = time.perf_counter()
        print(f"  [{target}] 수집 중...")
        try:
            media_list = fetch_business_discovery(target, limit=limit_per_account)
            for m in media_list:
                all_records.extend(_flatten_media(m, target, download=download))
            elapsed = time.perf_counter() - t0
            n_main = len([r for r in all_records if r["account"] == target and not r.get("is_carousel_child")])
            print(f"    -> {n_main}개 게시물 ({elapsed:.1f}초)")
        except Exception as e:
            print(f"    [오류] {e}")
        time.sleep(1)  # Rate limit

    if not all_records:
        return pd.DataFrame()

    df = pd.DataFrame(all_records)
    df["collected_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return df


def save_instagram_cache(df: pd.DataFrame, merge_with_existing: bool = False):
    """수집 데이터를 DB 캐시로 저장합니다.

    Args:
        df: 저장할 데이터
        merge_with_existing: True면 기존 캐시와 병합 (media_id 기준 dedupe, 최신 우선)
    """
    import pickle as _pickle
    from src import db

    new_main = 0
    if merge_with_existing:
        prev = load_instagram_cache()
        if not df.empty:
            new_main = len(df[df["is_carousel_child"] == False]) if "is_carousel_child" in df.columns else len(df)
        if not prev.empty and not df.empty:
            merged = pd.concat([prev, df], ignore_index=True)
            merged = merged.drop_duplicates(subset=["media_id"], keep="last")
            df = merged
        elif not prev.empty:
            df = prev

    blob = _pickle.dumps(df)
    db.execute(
        """INSERT INTO insta_cache (cache_key, data, updated_at)
           VALUES (%s, %s, %s)
           ON CONFLICT (cache_key) DO UPDATE SET
               data = EXCLUDED.data,
               updated_at = EXCLUDED.updated_at""",
        ("__default__", blob, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )

    if merge_with_existing and new_main > 0:
        print(f"  저장: insta_cache DB (당일 메인 {new_main}건 수집·병합, 총 {len(df)}건)")
    else:
        print(f"  저장: insta_cache DB ({len(df)}건)")
    try:
        df.to_csv(INSTA_CSV_PATH, index=False, encoding="utf-8-sig")
        print(f"  저장: {INSTA_CSV_PATH} (테이블용)")
    except PermissionError:
        print(f"  [경고] {INSTA_CSV_PATH} 저장 실패 (파일이 다른 프로그램에서 열려 있을 수 있음)")


def load_instagram_cache() -> pd.DataFrame:
    """캐시된 인스타그램 데이터를 DB에서 로드."""
    import pickle as _pickle
    from src import db
    try:
        cols, rows = db.execute(
            "SELECT data FROM insta_cache WHERE cache_key = %s",
            ("__default__",), fetch=True,
        )
        if not rows or rows[0][0] is None:
            return pd.DataFrame()
        return _pickle.loads(bytes(rows[0][0]))
    except Exception:
        return pd.DataFrame()


def fetch_and_save(force_refresh: bool = True):
    """수집 후 저장. force_refresh=True면 API 호출, False면 캐시만 로드."""
    if force_refresh:
        df = fetch_all_targets()
        if not df.empty:
            save_instagram_cache(df)
        return df
    return load_instagram_cache()


def fetch_posts_by_date(
    target_date: date,
    limit_per_account: int = 5,
    download_media: bool | None = None,
    targets: list[str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """target_date에 올라온 게시물만 반환 (수집 시점이 아닌 게시일 기준).

    - 계정당 limit_per_account건 API로 가져옴 (기본 5)
      - 대표 게시물(최대 3개)이 API 상단에 오므로, 여러 건 수집 후 날짜 필터링
    - timestamp(API): 게시물이 인스타에 올라온 시각
    - 날짜 불일치 시 제외 (target_date와 다르면 daily_df에 포함 안 함)
    - 미디어 파일 이미 저장되어 있으면 재다운로드 스킵 (_flatten_media)

    Returns:
        (merged_df, daily_df) - daily_df는 like_count+comments_count 내림차순
    """
    # 미디어 다운로드는 어제/오늘일 때만 수행 (기본)
    if download_media is None:
        kst = timezone(timedelta(hours=9))
        today_kst = datetime.now(kst).date()
        yesterday_kst = (datetime.now(kst) - timedelta(days=1)).date()
        download_media = target_date in (today_kst, yesterday_kst)

    tlist = targets if targets is not None else INSTAGRAM_TARGETS
    new_df = fetch_all_targets(
        targets=tlist,
        limit_per_account=limit_per_account,
        download=bool(download_media),
    )
    if new_df.empty:
        return load_instagram_cache(), pd.DataFrame()

    save_instagram_cache(new_df, merge_with_existing=True)
    merged = load_instagram_cache()

    # timestamp(게시일) → KST date 파싱 (수집일 collected_at 아님)
    kst = timezone(timedelta(hours=9))

    def to_kst_date(ts) -> date | None:
        if pd.isna(ts) or not ts:
            return None
        try:
            s = str(ts).replace("Z", "+00:00")
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(kst).date()
        except Exception:
            return None

    merged["_kst_date"] = merged["timestamp"].apply(to_kst_date)
    daily = merged[merged["_kst_date"] == target_date].copy()
    daily = daily.drop(columns=["_kst_date"], errors="ignore")
    merged = merged.drop(columns=["_kst_date"], errors="ignore")

    # 이번 실행 대상 계정만 (브랜드별 타깃)
    if tlist and "account" in daily.columns:
        daily = daily[daily["account"].isin(tlist)]

    # 메인 게시물만, engagement 순 정렬
    if "is_carousel_child" in daily.columns:
        daily = daily[daily["is_carousel_child"] == False]
    daily["_engagement"] = daily["like_count"].fillna(0).astype(int) + daily["comments_count"].fillna(0).astype(int)
    daily = daily.sort_values("_engagement", ascending=False).drop(columns=["_engagement"], errors="ignore")

    return merged, daily.reset_index(drop=True)


def fetch_and_detect_new() -> tuple[pd.DataFrame, pd.DataFrame]:
    """수집 후 이전 캐시와 비교해 신규 게시물만 반환.

    Returns:
        (전체_df, 신규_게시물_df) - 신규는 is_carousel_child=False인 메인 게시물만
        최초 실행(캐시 없음) 시에는 신규로 간주하지 않음 (초기화만 수행)
    """
    previous = load_instagram_cache()
    previous_ids = set()
    if not previous.empty and "is_carousel_child" in previous.columns:
        main_only = previous[previous["is_carousel_child"] == False]
        previous_ids = set(main_only["media_id"].astype(str))
    elif not previous.empty:
        previous_ids = set(previous["media_id"].astype(str))

    current = fetch_all_targets()
    if current.empty:
        return current, pd.DataFrame()

    # 신규 = 메인 게시물 중 이전에 없던 media_id
    # 최초 실행(previous 비어있음) 시에는 신규 알림 안 함 (캐시 초기화만)
    if "is_carousel_child" in current.columns:
        main = current[current["is_carousel_child"] == False].copy()
    else:
        main = current.copy()
    new_posts = pd.DataFrame()
    if not previous.empty:
        new_mask = ~main["media_id"].astype(str).isin(previous_ids)
        new_posts = main[new_mask]

    save_instagram_cache(current)
    return current, new_posts


if __name__ == "__main__":
    print("=" * 50)
    print("  Instagram 데이터 수집")
    print("=" * 50)
    print(f"  대상: {INSTAGRAM_TARGETS}")
    print()
    df = fetch_and_save(force_refresh=True)
    if df.empty:
        print("  수집된 데이터가 없습니다.")
    else:
        print(f"\n  총 {len(df)}건 (카루셀 하위 포함)")
        print(df[["account", "media_id", "like_count", "comments_count", "media_type"]].head(10).to_string())
