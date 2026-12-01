"""VAPID 키와 발송. 발송은 예외를 밖으로 내지 않는다(발행·nightly를 막지 않게).

- 키: `push_vapid_private.pem`(권한 600)·`push_vapid_public.txt`(브라우저에 줄 applicationServerKey, base64url). 값은 출력하지 않는다
- 404·410(구독 만료·해지)은 저장소에서 지운다. 그 밖의 실패는 결과에 이유 한 줄만
- 페이로드는 Declarative Web Push JSON(payload()). 서비스워커(site_src/static/sw.js)도 같은 것을 읽는다
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import push_dir
from .store import Store

PRIVATE_FILE = "push_vapid_private.pem"
PUBLIC_FILE = "push_vapid_public.txt"
DEFAULT_SUBJECT = "https://trendsit.jiseop.com"  # RFC 8292: mailto: 또는 https:. 애플이 거부하면 mailto:로(설계 문서 3장)
SITE_ORIGIN = "https://trendsit.jiseop.com"
GONE = (404, 410)
MAX_PAYLOAD = 3000  # 애플 상한 4KB보다 작게(암호화 덧붙임 여유)

WebPush = Callable[..., Any]


class KeysMissing(RuntimeError):
    pass


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def generate_keys(directory: Path | None = None, force: bool = False) -> Path:
    """P-256 키 한 쌍을 만든다. 이미 있으면 force 없이는 그대로(바꾸면 기존 구독이 모두 무효). 개인키 경로를 돌려준다."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    d = Path(directory) if directory else push_dir()
    priv, pub = d / PRIVATE_FILE, d / PUBLIC_FILE
    if priv.exists() and not force:
        raise FileExistsError(str(priv))
    d.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    fd = os.open(priv.with_suffix(".tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    os.replace(priv.with_suffix(".tmp"), priv)
    pub.write_text(_b64url(raw) + "\n", encoding="utf-8")
    return priv


def public_key(directory: Path | None = None) -> str:
    p = (Path(directory) if directory else push_dir()) / PUBLIC_FILE
    try:
        return p.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise KeysMissing(f"VAPID 공개키 없음: {p} (trendsit push keygen)") from None


def payload(title: str, body: str, path: str = "/", tag: str = "", origin: str = SITE_ORIGIN) -> dict[str, Any]:
    """Declarative Web Push 형식(iOS 18.4+는 서비스워커가 실패해도 이것으로 알림을 띄움). 서비스워커도 같은 JSON을 읽는다.
    경로는 사이트 안만(서비스워커도 같은 출처 경로로만 연다)."""
    if not path.startswith("/") or path.startswith("//"):
        path = "/"
    n = {"title": title[:80], "body": body[:300], "navigate": origin + path}
    if tag:
        n["tag"] = tag[:64]
    return {"web_push": 8030, "notification": n}


@dataclass
class Result:
    sent: int = 0
    removed: int = 0
    failed: list[str] = field(default_factory=list)  # "<호스트>: <이유>" 한 줄씩

    def line(self) -> str:
        s = f"알림 발송 {self.sent}건, 만료 제거 {self.removed}건, 실패 {len(self.failed)}건"
        return s + (f" ({'; '.join(self.failed[:3])})" if self.failed else "")


def _status(e: BaseException) -> int | None:
    resp = getattr(e, "response", None)
    code = getattr(resp, "status_code", None) or getattr(resp, "status", None)
    return code if isinstance(code, int) else None


def send_all(data: dict[str, Any], *, store: Store | None = None, directory: Path | None = None,
             subject: str = DEFAULT_SUBJECT, ttl: int = 86400, urgency: str = "normal", timeout: float = 10.0,
             webpush: WebPush | None = None) -> Result:
    """저장된 모든 구독에 보낸다. 어떤 실패도 예외로 올리지 않는다(키 없음·pywebpush 없음 포함, 결과 failed에 남김)."""
    res = Result()
    d = Path(directory) if directory else push_dir()
    store = store or Store(d)
    try:
        subs = store.list()
        if not subs:
            return res
        priv = d / PRIVATE_FILE
        if not priv.exists():
            raise KeysMissing(f"VAPID 개인키 없음: {priv}")
        if webpush is None:
            from pywebpush import webpush as _wp  # 선택 묶음 push

            webpush = _wp
        body = json.dumps(data, ensure_ascii=False)
        if len(body.encode()) > MAX_PAYLOAD:
            raise ValueError(f"페이로드 {len(body.encode())}바이트 > {MAX_PAYLOAD}")
    except Exception as e:  # noqa: BLE001 - 발송 준비 실패도 결과로만
        res.failed.append(f"준비: {type(e).__name__}: {e}"[:200])
        return res
    for s in subs:
        host = urlsplit(s.get("endpoint", "")).hostname or "?"
        try:
            webpush(subscription_info={"endpoint": s["endpoint"], "keys": s["keys"]}, data=body,
                    vapid_private_key=str(priv), vapid_claims={"sub": subject}, ttl=ttl,
                    headers={"Urgency": urgency}, timeout=timeout)
            res.sent += 1
            store.mark(s["endpoint"], True)
        except Exception as e:  # noqa: BLE001 - 한 기기 실패가 다른 기기·발행을 막지 않음
            code = _status(e)
            if code in GONE:
                store.drop_expired(s["endpoint"], f"만료 {code}")
                res.removed += 1
            else:
                res.failed.append(f"{host}: {code or type(e).__name__}"[:200])
                store.mark(s["endpoint"], False, f"{code or type(e).__name__}")
    return res
