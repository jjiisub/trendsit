"""관리 서버 보안: Cloudflare Access JWT 검증, 쓰기 요청 CSRF 검사(ADMIN_설계 6장 끝·7장).

Access JWT
- 헤더 `Cf-Access-Jwt-Assertion`. RS256 서명을 팀 공개 키(https://<팀>/cdn-cgi/access/certs, 1시간 캐시)로 검증하고
  aud(Access 앱 AUD 태그)·iss(https://<팀>)·exp를 본다. 없으면 401, 틀리면 403
- 설정: 환경 변수 TRENDSIT_ADMIN_ACCESS_TEAM(예: <팀>.cloudflareaccess.com)·TRENDSIT_ADMIN_ACCESS_AUD,
  없으면 ~/.config/trendsit/admin_access.json {"team_domain", "aud"}. 둘 다 없으면 서버가 시작하지 않는다
- 로컬 개발·테스트만: TRENDSIT_ADMIN_INSECURE_NO_ACCESS=1이면 검증을 끈다(시작 로그에 크게 경고)

CSRF(쓰기 = POST·PUT·PATCH·DELETE)
- 본문은 application/json만(아니면 415). Origin이 허용 목록과 같아야 하고(없으면 403), Sec-Fetch-Site가 있으면 same-origin만
- 이중 제출: 화면을 낼 때 서명한 토큰을 쿠키와 <meta>에 심고, 쓰기 요청의 X-Admin-Token 헤더가 쿠키와 같고 서명이 맞아야 한다
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

ACCESS_FILE = Path.home() / ".config" / "trendsit" / "admin_access.json"
JWT_HEADER = "Cf-Access-Jwt-Assertion"
TOKEN_HEADER = "X-Admin-Token"
KEY_CACHE_SEC = 3600
NO_ACCESS_ENV = "TRENDSIT_ADMIN_INSECURE_NO_ACCESS"


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message
        super().__init__(message)


class KeySource(Protocol):
    def get_signing_key_from_jwt(self, token: str) -> Any: ...


@dataclass
class AccessSettings:
    team_domain: str
    aud: str


def access_settings(env: dict[str, str] | None = None, path: Path | None = None) -> AccessSettings | None:
    env = env if env is not None else dict(os.environ)
    path = path or ACCESS_FILE
    team, aud = env.get("TRENDSIT_ADMIN_ACCESS_TEAM"), env.get("TRENDSIT_ADMIN_ACCESS_AUD")
    if not (team and aud) and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        team, aud = team or data.get("team_domain"), aud or data.get("aud")
    if not (team and aud):
        return None
    team = team.removeprefix("https://").rstrip("/")
    return AccessSettings(team, aud)


def access_disabled(env: dict[str, str] | None = None) -> bool:
    env = env if env is not None else dict(os.environ)
    return env.get(NO_ACCESS_ENV, "") in ("1", "true", "yes")


class AccessVerifier:
    def __init__(self, settings: AccessSettings, keys: KeySource | None = None, leeway: int = 30):
        import jwt  # 선택 의존성(admin 묶음)

        self._jwt = jwt
        self.settings = settings
        self.issuer = f"https://{settings.team_domain}"
        self.keys = keys or jwt.PyJWKClient(f"{self.issuer}/cdn-cgi/access/certs", cache_jwk_set=True,
                                            lifespan=KEY_CACHE_SEC, timeout=10)
        self.leeway = leeway

    def verify(self, token: str | None) -> dict[str, Any]:
        if not token:
            raise AuthError(401, "로그인 필요")
        jwt = self._jwt
        try:
            key = self.keys.get_signing_key_from_jwt(token)
            return jwt.decode(token, getattr(key, "key", key), algorithms=["RS256"], audience=self.settings.aud,
                              issuer=self.issuer, leeway=self.leeway,
                              options={"require": ["exp", "iat", "aud", "iss"]})
        except jwt.PyJWKClientError as e:
            raise AuthError(403, "인증 확인 실패") from e
        except jwt.PyJWTError as e:
            raise AuthError(403, "인증 확인 실패") from e


# ---------- CSRF ----------
class Csrf:
    def __init__(self, secret: bytes | None = None):
        self.secret = secret or secrets.token_bytes(32)

    def issue(self) -> str:
        raw = secrets.token_urlsafe(24)
        return f"{raw}.{self._sig(raw)}"

    def _sig(self, raw: str) -> str:
        return hmac.new(self.secret, raw.encode(), hashlib.sha256).hexdigest()[:32]

    def valid(self, token: str | None) -> bool:
        if not token or "." not in token or len(token) > 200:
            return False
        raw, sig = token.rsplit(".", 1)
        return hmac.compare_digest(sig, self._sig(raw))

    def check(self, header: str | None, cookie: str | None) -> None:
        if not header or not cookie or not hmac.compare_digest(header, cookie) or not self.valid(header):
            raise AuthError(403, "요청 토큰이 맞지 않음(화면을 새로 고친 뒤 다시)")


def check_origin(origin: str | None, fetch_site: str | None, allowed: set[str]) -> None:
    if not origin or origin not in allowed:
        raise AuthError(403, "허용하지 않는 출처")
    if fetch_site is not None and fetch_site != "same-origin":
        raise AuthError(403, "허용하지 않는 출처")


def parse_cookies(header: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (header or "").split(";"):
        k, sep, v = part.strip().partition("=")
        if sep and k:
            out.setdefault(k, v)
    return out
