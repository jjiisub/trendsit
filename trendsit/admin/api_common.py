"""관리 API 공통: 상수, ApiError, 입력 검증 도우미. api.py에서 나눠 옮겼고 api.py가 같은 이름으로 다시 내보낸다."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from ..core import config

KEYWORD_ID = re.compile(r"^[a-z0-9-]{2,40}$")
SOURCE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
PREVIEW_DAYS = 7
EXAMPLES = 8
PROBE_TTL = 600.0
PROBE_INTERVAL = 5.0
PROBE_CACHE_MAX = 20
URL_MAX = 2000


class ApiError(Exception):
    def __init__(self, status: int, message: str, field: str | None = None, extra: dict[str, Any] | None = None):
        self.status, self.message, self.field, self.extra = status, message, field, extra or {}
        super().__init__(message)


# ---------- 입력 검증 ----------
def _obj(body: Any, allowed: set[str], required: set[str] = frozenset()) -> dict[str, Any]:  # type: ignore[assignment]
    if not isinstance(body, dict):
        raise ApiError(422, "본문은 JSON 객체", "")
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise ApiError(422, f"알 수 없는 칸: {', '.join(unknown)}", unknown[0])
    missing = sorted(required - set(body))
    if missing:
        raise ApiError(422, "필수 칸 없음", missing[0])
    return body


def _text(v: Any, field: str, lo: int, hi: int) -> str:
    if not isinstance(v, str):
        raise ApiError(422, "문자열이어야 함", field)
    v = v.strip()
    if not lo <= len(v) <= hi:
        raise ApiError(422, f"{lo}~{hi}자", field)
    if any(unicodedata.category(c).startswith("C") for c in v):
        raise ApiError(422, "제어 문자·줄바꿈 금지", field)
    return v


def _bool(v: Any, field: str) -> bool:
    if not isinstance(v, bool):
        raise ApiError(422, "true 또는 false", field)
    return v


def _validation(e: ValidationError, prefix: str) -> ApiError:
    first = e.errors()[0]
    loc = config.loc_to_path(tuple(p for p in first["loc"] if not (isinstance(p, str) and "[" in p)))
    return ApiError(422, first["msg"].removeprefix("Value error, "), f"{prefix}.{loc}" if loc else prefix)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s if len(s) >= 2 else "kw-" + hashlib.sha1(name.encode()).hexdigest()[:6]
