"""관리 서버(/admin/): 표준 라이브러리 HTTP, 127.0.0.1만 바인딩. 앞단은 Cloudflare Access 경로 앱 + 터널 경로 규칙.

    uv run python -m trendsit admin serve [--port 8790] [--admin-dir data/admin] [--db data/trendsit.db]

모든 요청: Access JWT 검증(auth.py) → 경로 표(ROUTES)에서 찾기. 쓰기는 JSON·Origin·Sec-Fetch-Site·이중 제출 토큰.
오류 응답은 {"error", "field"?}만(내부 경로·추적 없음). 예상 밖 오류는 서버 로그에만 남기고 500 "내부 오류".
"""

from __future__ import annotations

import json
import re
import secrets
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from ..core import config
from . import auth
from .api import AdminApp, ApiError

HOST = "127.0.0.1"
DEFAULT_PORT = 8790
BODY_MAX = 64 * 1024
DEFAULT_ORIGIN = "https://trendsit.jiseop.com"
PAGE = Path(__file__).with_name("page.html")
SITE_CSS = (config.ROOT / "site_src" / "tokens.css", config.ROOT / "site_src" / "trendsit.css")
WRITE = {"POST", "PUT", "PATCH", "DELETE"}
SEG = r"([A-Za-z0-9_-]{1,40})"  # 경로의 id 한 칸(디코딩 전 원문에서 본다: %2F·.. 같은 것은 여기서 걸러진다)


@dataclass
class Settings:
    verifier: auth.AccessVerifier | None  # None = 검증 끔(로컬 개발만)
    origins: set[str]
    secure_cookie: bool = True
    csrf: auth.Csrf = field(default_factory=auth.Csrf)


Handler = Callable[["Req"], Any]


@dataclass
class Req:
    app: AdminApp
    method: str
    groups: tuple[str, ...]
    query: dict[str, list[str]]
    body: Any


def _routes(app: AdminApp) -> list[tuple[str, re.Pattern[str], Handler]]:
    r: list[tuple[str, str, Handler]] = [
        ("GET", r"/admin/api/state", lambda q: app.state()),
        ("GET", r"/admin/api/keywords", lambda q: app.keywords()),
        ("POST", r"/admin/api/keywords", lambda q: app.add_keyword(q.body)),
        ("PUT", rf"/admin/api/keywords/{SEG}", lambda q: app.update_keyword(q.groups[0], q.body)),
        ("PATCH", rf"/admin/api/keywords/{SEG}", lambda q: app.update_keyword(q.groups[0], q.body)),
        ("DELETE", rf"/admin/api/keywords/{SEG}", lambda q: app.delete_keyword(q.groups[0])),
        ("POST", rf"/admin/api/keywords/{SEG}/remove-alias", lambda q: app.alias(q.groups[0], q.body, remove=True)),
        ("POST", rf"/admin/api/keywords/{SEG}/restore-alias", lambda q: app.alias(q.groups[0], q.body, remove=False)),
        ("POST", rf"/admin/api/keywords/{SEG}/regenerate", lambda q: app.regenerate(q.groups[0], q.body)),
        ("GET", rf"/admin/api/keywords/{SEG}/preview",
         lambda q: app.keyword_preview(q.groups[0], _one(q.query, "remove"))),
        ("PUT", r"/admin/api/exclude", lambda q: app.set_exclude(q.body)),
        ("GET", r"/admin/api/sources", lambda q: app.sources()),
        ("POST", r"/admin/api/sources", lambda q: app.add_source(q.body)),
        ("POST", r"/admin/api/sources/probe", lambda q: app.probe(q.body)),
        ("PATCH", rf"/admin/api/sources/{SEG}", lambda q: app.patch_source(q.groups[0], q.body)),
        ("DELETE", rf"/admin/api/sources/{SEG}", lambda q: app.delete_source(q.groups[0])),
        ("GET", r"/admin/api/history", lambda q: app.history()),
        ("POST", r"/admin/api/revert", lambda q: app.revert(q.body)),
    ]
    return [(m, re.compile(f"^{p}$"), h) for m, p, h in r]


def _one(query: dict[str, list[str]], key: str) -> str | None:
    v = query.get(key)
    return v[0] if v else None


def make_handler(app: AdminApp, settings: Settings) -> type[BaseHTTPRequestHandler]:
    routes = _routes(app)

    class H(BaseHTTPRequestHandler):
        server_version = "trendsit-admin"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # 경로·상태만(헤더·본문·토큰은 남기지 않음)
            sys.stderr.write(f"[admin] {self.address_string()} {fmt % args}\n")

        # ---------- 응답 ----------
        def _send(self, status: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, data: Any, extra: dict[str, str] | None = None) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", extra)

        def _error(self, status: int, message: str, fld: str | None = None, extra: dict[str, Any] | None = None) -> None:
            body: dict[str, Any] = {"error": message}
            if fld is not None:
                body["field"] = fld
            body |= extra or {}
            self._json(status, body, {"Connection": "close"} if status >= 400 else None)

        def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
            # 표준 HTML 오류 페이지 대신 JSON(서버 정보·경로 노출 없음)
            self.close_connection = True
            self._error(code, {400: "잘못된 요청", 404: "없음", 414: "주소가 너무 김", 431: "헤더가 너무 큼",
                               501: "지원하지 않는 메서드"}.get(code, "오류"))

        # ---------- 진입 ----------
        def do_GET(self) -> None:
            self._handle("GET")

        def do_HEAD(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_PATCH(self) -> None:
            self._handle("PATCH")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

        def _handle(self, method: str) -> None:
            try:
                self._dispatch(method)
            except auth.AuthError as e:
                self._error(e.status, e.message)
            except ApiError as e:
                self._error(e.status, e.message, e.field, e.extra)
            except Exception:  # noqa: BLE001 - 내용은 로그에만
                traceback.print_exc(file=sys.stderr)
                self._error(500, "내부 오류")

        def _dispatch(self, method: str) -> None:
            raw = self.path
            if len(raw) > 4096:
                raise ApiError(414, "주소가 너무 김")
            parts = urlsplit(raw)
            path = parts.path
            # 1. 인증(경로와 상관없이 모든 요청)
            claims = None
            if settings.verifier is not None:
                claims = settings.verifier.verify(self.headers.get(auth.JWT_HEADER))
            self._claims = claims
            # 2. 경로: /admin/ 아래만. 디코딩하지 않은 원문으로 맞춘다(%2e%2e·//·\\ 우회 차단)
            if path == "/admin":
                return self._send(308, b"", "text/plain", {"Location": "/admin/"})
            if not path.startswith("/admin/") or "//" in path or "\\" in path or "/." in path or "%" in path:
                raise ApiError(404, "없음")
            if path == "/admin/" and method == "GET":
                return self._page()
            if path == "/admin/static/site.css" and method == "GET":
                css = b"".join(p.read_bytes() for p in SITE_CSS if p.exists())
                return self._send(200, css, "text/css; charset=utf-8")
            for m, pat, h in routes:
                mt = pat.match(path)
                if not mt:
                    continue
                if m != method:
                    continue
                body = self._body(method) if method in WRITE else None
                q = Req(app, method, tuple(unquote(g) for g in mt.groups()), parse_qs(parts.query), body)
                status = 201 if method == "POST" and path in ("/admin/api/keywords", "/admin/api/sources") else 200
                return self._json(status, h(q))
            if any(pat.match(path) for _, pat, _ in routes):
                raise ApiError(405, "허용하지 않는 메서드")
            raise ApiError(404, "없음")

        def _body(self, method: str) -> Any:
            # 3. 쓰기: 출처 → 토큰 → 형식 → 크기 순으로 확인
            auth.check_origin(self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site"), settings.origins)
            cookies = auth.parse_cookies(self.headers.get("Cookie"))
            settings.csrf.check(self.headers.get(auth.TOKEN_HEADER), cookies.get(self._cookie_name()))
            if self.headers.get("Transfer-Encoding"):
                raise ApiError(411, "Content-Length 필요")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError as e:
                raise ApiError(400, "잘못된 Content-Length") from e
            if n < 0:
                raise ApiError(400, "잘못된 Content-Length")
            if n > BODY_MAX:
                raise ApiError(413, f"본문은 {BODY_MAX // 1024}KB까지")
            if n == 0 and method == "DELETE":
                return None
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                raise ApiError(415, "본문은 application/json만")
            raw = self.rfile.read(n)
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise ApiError(400, "JSON 형식 오류") from e

        def _cookie_name(self) -> str:
            return "__Host-trendsit_admin" if settings.secure_cookie else "trendsit_admin"

        def _page(self) -> None:
            cookies = auth.parse_cookies(self.headers.get("Cookie"))
            token = cookies.get(self._cookie_name())
            if not settings.csrf.valid(token):
                token = settings.csrf.issue()
            nonce = secrets.token_urlsafe(16)
            html = PAGE.read_text(encoding="utf-8").replace("{{TOKEN}}", token).replace("{{NONCE}}", nonce)
            html = html.replace("{{AUTH}}", "Access" if settings.verifier else "검증 꺼짐(로컬 개발)")
            attrs = "Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if settings.secure_cookie else "")
            self._send(200, html.encode(), "text/html; charset=utf-8", {
                "Set-Cookie": f"{self._cookie_name()}={token}; {attrs}",
                "Content-Security-Policy": (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'self'; "
                                            "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; "
                                            "frame-ancestors 'none'")})

    return H


def build_settings(port: int, env: dict[str, str] | None = None) -> Settings:
    """환경 변수로 보안 설정. Access 설정이 없고 검증 끄기도 없으면 SystemExit(시작 거부)."""
    import os

    env = env if env is not None else dict(os.environ)
    origin = env.get("TRENDSIT_ADMIN_ORIGIN", DEFAULT_ORIGIN).rstrip("/")
    if auth.access_disabled(env):
        banner = "!" * 72
        print(f"{banner}\n!! 관리 서버: Access JWT 검증 꺼짐({auth.NO_ACCESS_ENV}=1). 로컬 개발·테스트 전용.\n"
              f"!! 이 상태로 터널에 붙이지 말 것.\n{banner}", file=sys.stderr)
        local = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        return Settings(None, {origin} | local, secure_cookie=False)
    s = auth.access_settings(env)
    if s is None:
        raise SystemExit("관리 서버 시작 거부: Access 설정 없음(TRENDSIT_ADMIN_ACCESS_TEAM·TRENDSIT_ADMIN_ACCESS_AUD "
                         f"또는 ~/.config/trendsit/admin_access.json). 로컬 개발만 {auth.NO_ACCESS_ENV}=1")
    try:
        verifier = auth.AccessVerifier(s)
    except ImportError as e:
        raise SystemExit("관리 서버 시작 거부: pyjwt[crypto]가 없음(uv sync --extra admin)") from e
    return Settings(verifier, {origin})


def serve(port: int = DEFAULT_PORT, admin_dir: Path | None = None, db_path: Path | None = None) -> None:
    from ..core import overlay

    settings = build_settings(port)
    app = AdminApp(admin_dir or overlay.admin_dir(), db_path=db_path)
    httpd = ThreadingHTTPServer((HOST, port), make_handler(app, settings))
    httpd.daemon_threads = True
    print(f"관리 서버 http://{HOST}:{port}/admin/ (설정 폴더 {app.store.dir.name}, 인증 "
          f"{'Access' if settings.verifier else '꺼짐'})", file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
