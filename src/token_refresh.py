"""Instagram/Facebook 장기 토큰 자동 교환 및 갱신."""

import os
import logging
import requests

logger = logging.getLogger("token_refresh")

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def exchange_for_long_lived_token():
    app_id = os.environ.get("APP_ID", "")
    app_secret = os.environ.get("APP_SECRET", "")
    short_token = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "")

    if not all([app_id, app_secret, short_token]):
        logger.warning("APP_ID, APP_SECRET, INSTAGRAM_ACCESS_TOKEN 중 누락된 값이 있습니다.")
        return None

    resp = requests.get(
        f"{GRAPH_API_BASE}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": short_token,
        },
        timeout=15,
    )
    data = resp.json()

    if "error" in data:
        logger.error(f"장기 토큰 교환 실패: {data['error'].get('message', data['error'])}")
        return None

    new_token = data.get("access_token")
    expires_in = data.get("expires_in", 0)
    days = expires_in // 86400 if expires_in else "?"

    if new_token:
        os.environ["INSTAGRAM_ACCESS_TOKEN"] = new_token
        logger.info(f"장기 토큰 교환 완료 (유효기간: ~{days}일)")
        return new_token

    logger.error(f"장기 토큰 교환 응답에 access_token 없음: {data}")
    return None


def refresh_long_lived_token():
    app_id = os.environ.get("APP_ID", "")
    app_secret = os.environ.get("APP_SECRET", "")
    current_token = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "")

    if not all([app_id, app_secret, current_token]):
        logger.warning("토큰 갱신에 필요한 환경변수가 누락되었습니다.")
        return None

    resp = requests.get(
        f"{GRAPH_API_BASE}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": current_token,
        },
        timeout=15,
    )
    data = resp.json()

    if "error" in data:
        logger.error(f"토큰 갱신 실패: {data['error'].get('message', data['error'])}")
        return None

    new_token = data.get("access_token")
    expires_in = data.get("expires_in", 0)
    days = expires_in // 86400 if expires_in else "?"

    if new_token:
        os.environ["INSTAGRAM_ACCESS_TOKEN"] = new_token
        logger.info(f"토큰 갱신 완료 (유효기간: ~{days}일)")
        return new_token

    logger.error(f"토큰 갱신 응답에 access_token 없음: {data}")
    return None


def ensure_valid_token():
    token = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "")
    if not token:
        logger.warning("INSTAGRAM_ACCESS_TOKEN이 설정되지 않았습니다.")
        return False

    resp = requests.get(
        f"{GRAPH_API_BASE}/debug_token",
        params={"input_token": token, "access_token": token},
        timeout=10,
    )
    data = resp.json()

    if "error" in data:
        logger.warning("현재 토큰이 만료됨. 장기 토큰 교환 시도...")
        return exchange_for_long_lived_token() is not None

    token_data = data.get("data", {})
    expires_at = token_data.get("expires_at", 0)
    is_valid = token_data.get("is_valid", False)

    if not is_valid:
        logger.warning("토큰이 유효하지 않음. 장기 토큰 교환 시도...")
        return exchange_for_long_lived_token() is not None

    import time
    remaining = expires_at - int(time.time()) if expires_at else 0
    remaining_days = remaining // 86400 if remaining > 0 else 0

    if expires_at == 0:
        logger.info("토큰 유효 (만료 없는 토큰)")
        return True

    if remaining_days < 7:
        logger.info(f"토큰 만료 {remaining_days}일 남음. 갱신 시도...")
        return refresh_long_lived_token() is not None

    logger.info(f"토큰 유효 (만료까지 {remaining_days}일)")
    return True
