"""Instagram/Facebook 장기 토큰 자동 교환 및 갱신.

갱신된 토큰은 프로세스 환경변수(os.environ)와 DB(app_secrets)에 함께 기록합니다.
os.environ만 갱신하면 재배포/재시작 시 옛 토큰으로 되돌아가므로, DB가 정본입니다.
"""

import os
import time
import logging

import requests

from src import db

logger = logging.getLogger("token_refresh")

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"

# app_secrets 키
TOKEN_SECRET_KEY = "instagram_access_token"

# 만료까지 이 일수 미만이면 미리 갱신
REFRESH_THRESHOLD_DAYS = 7

# _debug_token 판정 결과
TOKEN_VALID = "valid"
TOKEN_INVALID = "invalid"
TOKEN_UNKNOWN = "unknown"

# 토큰 자체가 죽었다고 단정할 수 있는 Graph API 오류 코드 (그 외는 판정 불가로 취급)
_AUTH_ERROR_CODES = {102, 190, 463, 467}


def _persist_token(token: str):
    """새 토큰을 현재 프로세스와 DB 양쪽에 반영."""
    os.environ["INSTAGRAM_ACCESS_TOKEN"] = token
    try:
        if not db.set_secret(TOKEN_SECRET_KEY, token):
            logger.warning("토큰이 DB에 저장되지 않았습니다 — 재시작 시 유실됩니다.")
    except Exception as e:
        logger.error(f"토큰 DB 저장 실패 (프로세스 메모리에만 반영됨): {e}")


def load_token_from_db():
    """DB에 저장된 토큰을 반환합니다 (없거나 DB 미사용이면 None)."""
    try:
        return db.get_secret(TOKEN_SECRET_KEY)
    except Exception as e:
        logger.warning(f"DB 토큰 조회 실패: {e}")
        return None


def _exchange(source_token: str, what: str):
    """fb_exchange_token 그랜트로 장기 토큰을 발급받습니다."""
    app_id = os.environ.get("APP_ID", "")
    app_secret = os.environ.get("APP_SECRET", "")

    if not all([app_id, app_secret, source_token]):
        logger.warning(f"{what}에 필요한 값(APP_ID, APP_SECRET, 토큰)이 누락되었습니다.")
        return None

    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": source_token,
            },
            timeout=15,
        )
        data = resp.json()
    except Exception as e:
        # timeout/연결 오류/비정상 JSON. 호출부가 '현재 토큰 유지' 분기를 타야 하므로
        # 예외를 밖으로 던지지 않고 None을 반환한다.
        logger.error(f"{what} 요청 실패: {e}")
        return None

    if "error" in data:
        logger.error(f"{what} 실패: {data['error'].get('message', data['error'])}")
        return None

    new_token = data.get("access_token")
    if not new_token:
        logger.error(f"{what} 응답에 access_token 없음: {data}")
        return None

    expires_in = data.get("expires_in", 0)
    days = expires_in // 86400 if expires_in else "?"
    _persist_token(new_token)
    logger.info(f"{what} 완료 (유효기간: ~{days}일)")
    return new_token


def exchange_for_long_lived_token(source_token: str | None = None):
    token = source_token or os.environ.get("INSTAGRAM_ACCESS_TOKEN", "")
    return _exchange(token, "장기 토큰 교환")


def refresh_long_lived_token(source_token: str | None = None):
    token = source_token or os.environ.get("INSTAGRAM_ACCESS_TOKEN", "")
    return _exchange(token, "토큰 갱신")


def _debug_token(token: str):
    """debug_token 결과를 (상태, expires_at)로 반환.

    상태는 VALID / INVALID / UNKNOWN 셋 중 하나입니다. 네트워크 오류나 일시적
    API 오류는 '무효'가 아니라 '판정 불가(UNKNOWN)'이며, 이 둘을 섞으면 멀쩡한
    최신 토큰을 옛 토큰으로 되돌리는 사고가 납니다.
    """
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/debug_token",
            params={"input_token": token, "access_token": token},
            timeout=10,
        )
        data = resp.json()
    except Exception as e:
        logger.warning(f"debug_token 호출 실패 (판정 불가): {e}")
        return TOKEN_UNKNOWN, 0

    if "error" in data:
        err = data["error"]
        code = err.get("code")
        message = err.get("message", err)
        if code in _AUTH_ERROR_CODES:
            logger.warning(f"토큰이 유효하지 않음 (code={code}): {message}")
            return TOKEN_INVALID, 0
        # rate limit(4/17/32/613), 일시 장애(1/2) 등 — 토큰 문제로 단정할 수 없음
        logger.warning(f"토큰 검증 불가 (code={code}): {message}")
        return TOKEN_UNKNOWN, 0

    token_data = data.get("data", {})
    if not token_data.get("is_valid", False):
        return TOKEN_INVALID, 0
    return TOKEN_VALID, int(token_data.get("expires_at", 0) or 0)


def ensure_valid_token():
    """유효한 토큰을 확보하고 env/DB를 동기화합니다.

    DB에 저장된 토큰(갱신 결과)을 우선 사용하되, 그것이 '명확히 무효'일 때만
    환경변수 토큰으로 폴백합니다. (Secrets를 수동으로 새로 넣은 경우를 살리기 위함)
    검증 자체가 실패한 경우(네트워크/일시 API 오류)는 폴백하지 않습니다.
    """
    env_token = (os.environ.get("INSTAGRAM_ACCESS_TOKEN", "") or "").strip()
    db_token = load_token_from_db()

    candidates = []
    for t in (db_token, env_token):
        if t and t not in candidates:
            candidates.append(t)

    if not candidates:
        logger.warning("사용 가능한 INSTAGRAM_ACCESS_TOKEN이 없습니다 (env/DB 모두 비어 있음).")
        return False

    for token in candidates:
        status, expires_at = _debug_token(token)

        if status == TOKEN_UNKNOWN:
            # 판정 불가 — 이 후보가 죽었다는 근거가 없다. 다음(더 오래된) 후보로
            # 폴백하면 최신 토큰을 옛 토큰으로 덮어쓰는 사고가 나므로, 현재 후보를
            # 그대로 쓰되 DB는 건드리지 않는다.
            os.environ["INSTAGRAM_ACCESS_TOKEN"] = token
            logger.warning("토큰 유효성 판정 불가 — 현재 후보를 유지하고 DB 저장/폴백은 생략합니다.")
            return True

        if status == TOKEN_INVALID:
            logger.warning("토큰이 유효하지 않음 — 다음 후보로 넘어갑니다.")
            continue

        # 여기서부터 이 후보는 검증된 유효 토큰이다. 갱신을 시도하기 전에 먼저
        # env/DB에 반영해 둔다. 갱신 단계에서 무슨 일이 생겨도 최소한 이 토큰은
        # 남아 있어야 실제 Instagram 호출이 옛 토큰으로 나가지 않는다.
        _persist_token(token)

        if expires_at == 0:
            logger.info("토큰 유효 (만료 없는 토큰)")
            return True

        remaining_days = max(0, (expires_at - int(time.time())) // 86400)
        if remaining_days < REFRESH_THRESHOLD_DAYS:
            logger.info(f"토큰 만료 {remaining_days}일 남음. 갱신 시도...")
            if not refresh_long_lived_token(token):
                logger.warning("갱신 실패 — 아직 유효한 현재 토큰을 유지합니다.")
        else:
            logger.info(f"토큰 유효 (만료까지 {remaining_days}일)")

        return True

    logger.warning("유효한 토큰이 없습니다. 장기 토큰 교환 시도...")
    return exchange_for_long_lived_token(candidates[0]) is not None
