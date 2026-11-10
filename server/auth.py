"""카카오 로그인과 세션.

DB에는 카카오 회원 번호(users.kakao_id)만 남긴다. 비밀번호·이메일은 받지 않는다.
세션은 서명한 쿠키 하나다 (서버에 세션 저장소 없음): {"kakao_id", "nickname"} + HMAC.

  카카오 개발자 콘솔에서 할 일 (식당 검색에 쓰는 같은 앱)
    - 카카오 로그인 활성화
    - Redirect URI: {LUNCH_UI_URL 또는 http://localhost:8501}/api/auth/kakao/callback
    - 동의 항목: 닉네임 (프로필 정보)
  .env: KAKAO_REST_API_KEY(이미 있음), SESSION_SECRET(아무 긴 무작위 문자열), 선택 KAKAO_CLIENT_SECRET
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from urllib.parse import urlencode

import httpx

SESSION_COOKIE = "lunch_session"
STATE_COOKIE = "lunch_oauth_state"
SESSION_DAYS = 30
AUTHORIZE = "https://kauth.kakao.com/oauth/authorize"
TOKEN = "https://kauth.kakao.com/oauth/token"
ME = "https://kapi.kakao.com/v2/user/me"

_fallback = secrets.token_hex(32)


class AuthError(RuntimeError):
    pass


def secret() -> bytes:
    s = os.environ.get("SESSION_SECRET")
    if not s:  # 없으면 프로세스마다 새로 만든다: API를 다시 띄우면 모두 다시 로그인해야 한다
        if not getattr(secret, "warned", False):
            secret.warned = True
            print("SESSION_SECRET이 없어 임시 값을 써요. API를 다시 띄우면 로그인이 풀려요 (.env에 넣어 주세요).",
                  file=sys.stderr)
        s = _fallback
    return s.encode()


def sign(data: dict, days: float = SESSION_DAYS) -> str:
    body = base64.urlsafe_b64encode(json.dumps(data | {"exp": int(time.time() + days * 86400)},
                                               ensure_ascii=False).encode()).decode()
    return f"{body}.{hmac.new(secret(), body.encode(), hashlib.sha256).hexdigest()}"


def unsign(token: str | None) -> dict | None:
    """서명이 맞고 만료 전이면 내용, 아니면 None."""
    if not token or "." not in token:
        return None
    body, mac = token.rsplit(".", 1)
    if not hmac.compare_digest(mac, hmac.new(secret(), body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(body.encode()))
    except ValueError:
        return None
    return data if data.get("exp", 0) > time.time() else None


def public_url() -> str:
    return (os.environ.get("LUNCH_UI_URL") or "http://localhost:8501").rstrip("/")


def redirect_uri() -> str:
    return f"{public_url()}/api/auth/kakao/callback"


def client_id() -> str:
    key = os.environ.get("KAKAO_REST_API_KEY")
    if not key:
        raise AuthError("KAKAO_REST_API_KEY가 없어 카카오 로그인을 할 수 없어요 (.env).")
    return key


def authorize_url(state: str) -> str:
    return f"{AUTHORIZE}?" + urlencode({"client_id": client_id(), "redirect_uri": redirect_uri(),
                                        "response_type": "code", "state": state})


def kakao_account(code: str, transport=None) -> dict:
    """인가 코드 → 카카오 회원 번호·닉네임. 실패하면 AuthError."""
    form = {"grant_type": "authorization_code", "client_id": client_id(), "redirect_uri": redirect_uri(), "code": code}
    if cs := os.environ.get("KAKAO_CLIENT_SECRET"):
        form["client_secret"] = cs
    try:
        with httpx.Client(timeout=10, transport=transport) as c:
            tok = c.post(TOKEN, data=form)
            if tok.status_code != 200:
                raise AuthError(f"카카오 토큰 발급 실패 ({tok.status_code}): {tok.text[:200]}")
            me = c.get(ME, headers={"Authorization": f"Bearer {tok.json()['access_token']}"})
            me.raise_for_status()
    except httpx.HTTPError as e:
        raise AuthError(f"카카오에 연결하지 못했어요: {e}")
    data = me.json()
    nickname = (data.get("properties") or {}).get("nickname") or \
        (data.get("kakao_account") or {}).get("profile", {}).get("nickname") or "카카오 사용자"
    return {"kakao_id": f"kakao:{data['id']}", "nickname": nickname}


def safe_next(path: str | None) -> str:
    """로그인 뒤 돌아갈 곳. 이 화면 안의 경로만 (다른 사이트로 보내는 열린 리다이렉트를 막는다)."""
    return path if path and path.startswith("/") and not path.startswith("//") else "/"
