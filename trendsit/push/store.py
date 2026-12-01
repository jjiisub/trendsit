"""구독 저장소(JSON 파일 하나)와 일회용 등록 코드.

- 구독: `{"subscriptions": [{"endpoint", "keys": {"p256dh", "auth"}, "label", "created_at"}]}`. endpoint가 같으면 덮어씀
- 쓰기는 flock + 임시 파일 rename, 권한 600. 개수 상한(MAX_SUBS)으로 파일이 끝없이 늘지 않게 한다
- 등록 코드: 관리 화면(Access 로그인)에서 발급, 홈 화면 앱에서 입력. 한 번에 하나, 짧은 수명, 1회용, 틀린 입력 횟수 상한.
  파일에는 코드의 해시만 남긴다
"""

from __future__ import annotations

import base64
import binascii
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import push_dir

SUBS_FILE = "push_subscriptions.json"
CODES_FILE = "push_codes.json"
MAX_SUBS = 10  # 사용자 1명 · 기기 몇 대. 넘으면 가장 오래된 것부터 밀어냄
MAX_LABEL = 40
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # 헷갈리는 0·O·1·I·L 뺌(31자)
CODE_LEN = 10  # 31^10 ≈ 8.2e14
CODE_TTL_SEC = 600
CODE_MAX_TRIES = 5


class InvalidSubscription(ValueError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _b64url_len(s: Any) -> int:
    if not isinstance(s, str) or not s or len(s) > 200:
        return -1
    try:
        return len(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)))
    except (binascii.Error, ValueError):
        return -1


def validate(sub: Any) -> dict[str, Any]:
    """브라우저 PushSubscription.toJSON() → 저장할 최소 형태. 틀리면 InvalidSubscription."""
    if not isinstance(sub, dict):
        raise InvalidSubscription("객체가 아님")
    ep = sub.get("endpoint")
    if not isinstance(ep, str) or len(ep) > 1024:
        raise InvalidSubscription("endpoint 없음")
    u = urlsplit(ep)
    if u.scheme != "https" or not u.hostname:
        raise InvalidSubscription("endpoint는 https 주소")
    keys = sub.get("keys") or {}
    if _b64url_len(keys.get("p256dh")) != 65:  # 압축 안 한 P-256 점
        raise InvalidSubscription("keys.p256dh 형식")
    if _b64url_len(keys.get("auth")) != 16:
        raise InvalidSubscription("keys.auth 형식")
    return {"endpoint": ep, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}}


class Store:
    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else push_dir()
        self.path = self.dir / SUBS_FILE
        self.codes_path = self.dir / CODES_FILE

    # ---------- 파일 ----------
    @contextmanager
    def _locked(self, path: Path) -> Iterator[dict[str, Any]]:
        """읽기·수정·쓰기를 잠금 안에서. yield한 dict를 고치면 끝에 저장한다."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(path.with_name(path.name + ".lock"), "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            data = self._read(path)
            before = json.dumps(data, sort_keys=True)
            yield data
            if json.dumps(data, sort_keys=True) != before:
                tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                os.replace(tmp, path)

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError:
            # 깨진 파일은 지우지 않고 옆으로 옮겨 둔다(손으로 확인)
            path.replace(path.with_name(f"{path.name}.broken-{int(time.time())}"))
            return {}
        return data if isinstance(data, dict) else {}

    # ---------- 구독 ----------
    def list(self) -> list[dict[str, Any]]:
        return list(self._read(self.path).get("subscriptions", []))

    def add(self, sub: Any, label: str = "") -> dict[str, Any]:
        rec = validate(sub)
        rec["label"] = str(label or "")[:MAX_LABEL]
        rec["created_at"] = _now()
        with self._locked(self.path) as data:
            subs = [s for s in data.get("subscriptions", []) if s.get("endpoint") != rec["endpoint"]]
            subs.append(rec)
            data["subscriptions"] = subs[-MAX_SUBS:]
        return rec

    def remove(self, endpoint: str) -> bool:
        with self._locked(self.path) as data:
            subs = data.get("subscriptions", [])
            keep = [s for s in subs if s.get("endpoint") != endpoint]
            if len(keep) == len(subs):
                return False
            data["subscriptions"] = keep
        return True

    def mark(self, endpoint: str, ok: bool, why: str = "") -> None:
        """발송 결과를 그 구독에 남긴다(마지막 성공 시각·마지막 실패). 관리 화면 기기 목록이 읽는다."""
        with self._locked(self.path) as data:
            for s in data.get("subscriptions", []):
                if s.get("endpoint") == endpoint:
                    if ok:
                        s["last_ok_at"] = _now()
                        s.pop("last_error", None)
                    else:
                        s["last_error"] = {"at": _now(), "why": str(why)[:80]}

    def drop_expired(self, endpoint: str, why: str) -> bool:
        """만료(404·410)된 구독을 지우고 정리 기록(최근 10건)에 남긴다."""
        with self._locked(self.path) as data:
            subs = data.get("subscriptions", [])
            gone = [s for s in subs if s.get("endpoint") == endpoint]
            if not gone:
                return False
            data["subscriptions"] = [s for s in subs if s.get("endpoint") != endpoint]
            log = data.get("removed", [])
            log.append({"label": gone[0].get("label") or "", "at": _now(), "why": str(why)[:40]})
            data["removed"] = log[-10:]
        return True

    def removed_log(self) -> list[dict[str, Any]]:
        return list(self._read(self.path).get("removed", []))

    # ---------- 일회용 등록 코드 ----------
    @staticmethod
    def _hash(code: str) -> str:
        return hashlib.sha256(code.strip().upper().replace("-", "").replace(" ", "").encode()).hexdigest()

    def issue_code(self, now: float | None = None) -> tuple[str, float]:
        """새 코드(이전 코드는 무효). (보여 줄 코드 'ABCDE-FGHJK', 만료 시각 epoch)."""
        now = time.time() if now is None else now
        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        exp = now + CODE_TTL_SEC
        with self._locked(self.codes_path) as data:
            data.clear()
            data.update({"hash": self._hash(raw), "expires": exp, "tries_left": CODE_MAX_TRIES})
        return f"{raw[:5]}-{raw[5:]}", exp

    def code_active(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        d = self._read(self.codes_path)
        return bool(d.get("hash")) and d.get("expires", 0) > now and d.get("tries_left", 0) > 0

    def claim_code(self, code: Any, now: float | None = None) -> bool:
        """맞으면 True(코드 소멸). 틀리면 남은 횟수 1 감소, 0이 되거나 만료면 코드 소멸."""
        now = time.time() if now is None else now
        if not isinstance(code, str) or len(code) > 32:
            code = ""
        with self._locked(self.codes_path) as data:
            if not data.get("hash"):
                return False
            if data.get("expires", 0) <= now or data.get("tries_left", 0) <= 0:
                data.clear()
                return False
            if hmac.compare_digest(data["hash"], self._hash(code)):
                data.clear()
                return True
            data["tries_left"] = data.get("tries_left", 0) - 1
            if data["tries_left"] <= 0:
                data.clear()
            return False

    def revoke_code(self) -> None:
        with self._locked(self.codes_path) as data:
            data.clear()
