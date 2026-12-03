"""관리 서버(/admin/): 표준 라이브러리 HTTP, 127.0.0.1만 바인딩. 앞단은 Cloudflare Access 경로 앱 + 터널 경로 규칙.

    uv run python -m trendsit admin serve [--port 8790] [--admin-dir data/admin] [--db data/trendsit.db]

모든 요청: Access JWT 검증(auth.py) → 경로 표(ROUTES)에서 찾기. 쓰기는 JSON·Origin·Sec-Fetch-Site·이중 제출 토큰.
오류 응답은 {"error", "field"?}만(내부 경로·추적 없음). 예상 밖 오류는 서버 로그에만 남기고 500 "내부 오류".
"""

from __future__ import annotations

import hashlib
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
UI = Path(__file__).with_name("ui")
SITE_CSS = (config.ROOT / "site_src" / "tokens.css", config.ROOT / "site_src" / "trendsit.css")
FONTS = config.ROOT / "site_src" / "static" / "fonts"
# 화면 6개(경로 → (파일, 제목)). 실행 기록 화면의 회차별 상세는 /admin/runs/<…>/ 정적 파일(build_runs, site_admin/runs)
PAGES = {"/admin/": ("home", "브리핑 관리"), "/admin/find": ("find", "글 찾기"), "/admin/rules": ("rules", "기준 설정"),
         "/admin/sources": ("sources", "소스"), "/admin/runs": ("runs", "실행 기록"), "/admin/notify": ("notify", "알림")}
STATIC = {f: ("text/javascript; charset=utf-8" if f.endswith(".js") else "text/css; charset=utf-8")
          for f in ("a.js", "rank.js", "home.js", "find.js", "rules.js", "sources.js", "runs.js", "notify.js", "admin.css")}
FONT_FILE = re.compile(r"^/admin/static/fonts/(Pretendard-(?:Regular|Medium)\.(?:core|rest)\.woff2)$")
RUNS_DIR = config.ROOT / "site_admin" / "runs"  # build.py가 site 옆에 만든다. TRENDSIT_ADMIN_RUNS_DIR로 바꿀 수 있음
PUSH_PREFIX = "/admin/push"
WRITE = {"POST", "PUT", "PATCH", "DELETE"}
SEG = r"([A-Za-z0-9_-]{1,40})"  # 경로의 id 한 칸(디코딩 전 원문에서 본다: %2F·.. 같은 것은 여기서 걸러진다)


@dataclass
class Settings:
    verifier: auth.AccessVerifier | None  # None = 검증 끔(로컬 개발만)
    origins: set[str]
    secure_cookie: bool = True
    csrf: auth.Csrf = field(default_factory=auth.Csrf)
    runs_dir: Path = RUNS_DIR


IMMUTABLE = "private, max-age=31536000, immutable"  # 주소에 내용 해시(?v=)가 붙은 정적 응답만
STATIC_REF = re.compile(r'(/admin/static/[A-Za-z0-9_.-]+\.(?:js|css))"')
_HASHES: dict[str, tuple[tuple[int, int], str]] = {}


def _hash(*paths: Path) -> str:
    """파일 내용 해시 10자(파일별로 수정 시각·크기가 같으면 다시 읽지 않음). 내용이 바뀌면 주소가 바뀌어 캐시가 무효화된다."""
    h = hashlib.sha256()
    for p in paths:
        try:
            st = p.stat()
        except OSError:
            continue
        key = (st.st_mtime_ns, st.st_size)
        hit = _HASHES.get(str(p))
        if hit is None or hit[0] != key:
            hit = (key, hashlib.sha256(p.read_bytes()).hexdigest())
            _HASHES[str(p)] = hit
        h.update(hit[1].encode())
    return h.hexdigest()[:10]


def _static_paths(name: str) -> tuple[Path, ...]:
    if name == "site.css":
        return SITE_CSS
    if name == "fonts.css":  # 글꼴 주소의 해시가 fonts.css 안에 들어가므로 글꼴 파일도 같이 본다
        return tuple(sorted(FONTS.glob("Pretendard-*.woff2"))) + (Path(__file__),)
    return (UI / name,)


def versioned(html: str) -> str:
    """HTML의 /admin/static/*.js·css 주소에 ?v=<내용 해시>를 붙인다."""
    return STATIC_REF.sub(lambda m: f'{m.group(1)}?v={_hash(*_static_paths(m.group(1).rsplit("/", 1)[1]))}"', html)


def fonts_css() -> bytes:
    out = []
    for w, name in ((400, "Regular"), (500, "Medium")):
        for part, rng in (("rest", ";unicode-range:U+AC00-D7A3"), ("core", "")):
            f = f"Pretendard-{name}.{part}.woff2"
            out.append(f'@font-face{{font-family:"Pretendard";font-weight:{w};font-display:swap;'
                       f'src:url("fonts/{f}?v={_hash(FONTS / f)}") format("woff2"){rng}}}')
    return ("\n".join(out) + "\n").encode()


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
        ("GET", r"/admin/api/week", lambda q: app.week_view()),
        ("GET", r"/admin/api/sources/candidates", lambda q: app.source_candidates()),
        ("GET", r"/admin/api/week/items", lambda q: app.week_items()),
        ("GET", r"/admin/api/keywords/stats", lambda q: app.keyword_stats()),
        ("POST", r"/admin/api/keywords/preview", lambda q: app.keyword_batch_preview(q.body)),
        ("GET", r"/admin/api/find/keyword-count", lambda q: app.keyword_count(_one(q.query, "name"))),
        ("GET", r"/admin/api/rank", lambda q: app.rank_view()),
        ("POST", r"/admin/api/rank/preview", lambda q: app.rank_preview(q.body)),
        ("PUT", r"/admin/api/rank", lambda q: app.rank_put(q.body)),
        ("GET", r"/admin/api/topics", lambda q: app.topics_view()),
        ("PUT", r"/admin/api/topics", lambda q: app.topics_put(q.body)),
        ("GET", r"/admin/api/runs", lambda q: app.runs_view()),
        ("GET", r"/admin/api/notify", lambda q: app.notify_view()),
        ("PUT", r"/admin/api/notify", lambda q: app.notify_put(q.body)),
        ("GET", r"/admin/api/pending", lambda q: {"pending": app.pending()}),
        ("POST", r"/admin/api/pending/revert", lambda q: app.pending_revert(q.body)),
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
            extra = dict(extra or {})
            self.send_header("Cache-Control", extra.pop("Cache-Control", "no-store"))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in extra.items():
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
            # 0. 알림 코드 등록(홈 화면 앱): Access Bypass 경로. 코드(10분·1회·5번)가 막는다(PUSH_설계 4장)
            push = getattr(app, "push_app", None)
            if push is not None and (path == f"{PUSH_PREFIX}/claim" or path.startswith(f"{PUSH_PREFIX}/claim/")) \
                    and "%" not in path and "/." not in path and "//" not in path:
                return self._push(push, method)
            # 1. 인증(경로와 상관없이 모든 요청)
            claims = None
            if settings.verifier is not None:
                claims = settings.verifier.verify(self.headers.get(auth.JWT_HEADER))
            self._claims = claims
            if settings.verifier is None and path == "/sw.js" and method == "GET":  # 로컬 개발만: 알림 등록 시험용
                return self._send(200, (config.ROOT / "site_src" / "static" / "sw.js").read_bytes(),
                                  "text/javascript; charset=utf-8", {"Service-Worker-Allowed": "/"})
            # 2. 경로: /admin/ 아래만. 디코딩하지 않은 원문으로 맞춘다(%2e%2e·//·\\ 우회 차단)
            if path == "/admin":
                return self._send(308, b"", "text/plain", {"Location": "/admin/"})
            if not path.startswith("/admin/") or "//" in path or "\\" in path or "/." in path or "%" in path:
                raise ApiError(404, "없음")
            if path in PAGES and method == "GET":
                return self._page(*PAGES[path])
            # 정적: 주소에 ?v=(내용 해시)가 있으면 오래 캐시(내용이 바뀌면 HTML이 새 주소를 준다), 없으면 no-store
            cache = {"Cache-Control": IMMUTABLE} if "v" in parse_qs(parts.query) else None
            if path == "/admin/static/site.css" and method == "GET":
                css = b"".join(p.read_bytes() for p in SITE_CSS if p.exists())
                return self._send(200, css, "text/css; charset=utf-8", cache)
            if path == "/admin/static/fonts.css" and method == "GET":
                return self._send(200, fonts_css(), "text/css; charset=utf-8", cache)
            if method == "GET" and path.startswith("/admin/static/"):
                name = path[len("/admin/static/"):]
                if name in STATIC and (UI / name).exists():
                    return self._send(200, (UI / name).read_bytes(), STATIC[name], cache)
                fm = FONT_FILE.match(path)
                if fm and (FONTS / fm.group(1)).exists():
                    return self._send(200, (FONTS / fm.group(1)).read_bytes(), "font/woff2",
                                      cache or {"Cache-Control": "max-age=86400"})
                raise ApiError(404, "없음")
            if push is not None and (path == PUSH_PREFIX or path.startswith(PUSH_PREFIX + "/")):
                if method in WRITE:  # 관리 화면에서 보내는 쓰기는 관리 API와 같은 출처·토큰 검사
                    auth.check_origin(self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site"), settings.origins)
                    settings.csrf.check(self.headers.get(auth.TOKEN_HEADER),
                                        auth.parse_cookies(self.headers.get("Cookie")).get(self._cookie_name()))
                return self._push(push, method)
            if method == "GET" and path.startswith("/admin/runs/"):
                return self._runs_static(path)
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

        def _page(self, name: str, title: str) -> None:
            cookies = auth.parse_cookies(self.headers.get("Cookie"))
            token = cookies.get(self._cookie_name())
            if not settings.csrf.valid(token):
                token = settings.csrf.issue()
            nonce = secrets.token_urlsafe(16)
            head = (UI / "_head.html").read_text(encoding="utf-8").replace("{{TITLE}}", title if name == "home" else f"{title} - 브리핑 관리")
            html = (UI / f"{name}.html").read_text(encoding="utf-8").replace("{{HEAD}}", head)
            html = versioned(html).replace("{{TOKEN}}", token).replace("{{NONCE}}", nonce)
            attrs = "Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if settings.secure_cookie else "")
            self._send(200, html.encode(), "text/html; charset=utf-8", {
                "Set-Cookie": f"{self._cookie_name()}={token}; {attrs}",
                "Content-Security-Policy": (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'self'; "
                                            "font-src 'self'; connect-src 'self'; img-src 'self'; worker-src 'self'; "
                                            "manifest-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")})

        def _push(self, push: Any, method: str) -> None:
            n = int(self.headers.get("Content-Length") or 0) if method in WRITE else 0
            if n > BODY_MAX:
                raise ApiError(413, "본문이 큼")
            body = self.rfile.read(n) if n > 0 else b""
            status, headers, out = push.handle(method, self.path, dict(self.headers.items()), body)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(out)

        def _runs_static(self, path: str) -> None:
            """옮긴 실행 기록 상세(build_runs → site_admin/runs). 정규화 뒤 폴더 밖이면 404."""
            rel = path[len("/admin/runs/"):]
            root = settings.runs_dir.resolve()
            target = (root / rel).resolve()
            if target.is_dir():
                target = target / "index.html"
            if not str(target).startswith(str(root) + "/") or not target.is_file():
                raise ApiError(404, "없음")
            ctype = "text/html; charset=utf-8" if target.suffix == ".html" else "text/css; charset=utf-8" \
                if target.suffix == ".css" else "application/octet-stream"
            self._send(200, target.read_bytes(), ctype)

    return H


def _warm(app: AdminApp) -> None:
    """첫 화면이 느리지 않게 지난주 낱말 표를 미리 만든다(실패해도 화면은 그때 다시 계산)."""
    try:
        app.keyword_stats()
    except Exception:  # noqa: BLE001
        pass


def build_settings(port: int, env: dict[str, str] | None = None) -> Settings:
    """환경 변수로 보안 설정. Access 설정이 없고 검증 끄기도 없으면 SystemExit(시작 거부)."""
    import os

    env = env if env is not None else dict(os.environ)
    origin = env.get("TRENDSIT_ADMIN_ORIGIN", DEFAULT_ORIGIN).rstrip("/")
    runs_dir = Path(env["TRENDSIT_ADMIN_RUNS_DIR"]) if env.get("TRENDSIT_ADMIN_RUNS_DIR") else RUNS_DIR
    if auth.access_disabled(env):
        banner = "!" * 72
        print(f"{banner}\n!! 관리 서버: Access JWT 검증 꺼짐({auth.NO_ACCESS_ENV}=1). 로컬 개발·테스트 전용.\n"
              f"!! 이 상태로 터널에 붙이지 말 것.\n{banner}", file=sys.stderr)
        local = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        return Settings(None, {origin} | local, secure_cookie=False, runs_dir=runs_dir)
    s = auth.access_settings(env)
    if s is None:
        raise SystemExit("관리 서버 시작 거부: Access 설정 없음(TRENDSIT_ADMIN_ACCESS_TEAM·TRENDSIT_ADMIN_ACCESS_AUD "
                         f"또는 ~/.config/trendsit/admin_access.json). 로컬 개발만 {auth.NO_ACCESS_ENV}=1")
    try:
        verifier = auth.AccessVerifier(s)
    except ImportError as e:
        raise SystemExit("관리 서버 시작 거부: pyjwt[crypto]가 없음(uv sync --extra admin)") from e
    return Settings(verifier, {origin}, runs_dir=runs_dir)


def _latest_brief(app: Any) -> dict[str, Any] | None:
    """시험 알림 내용: 가장 최근 발행 주의 실제 브리핑 알림(push.hooks와 같은 제목·본문·주소)."""
    from ..push import hooks as push_hooks

    with app._db() as conn:
        return push_hooks.latest_brief_payload(conn) if conn is not None else None


def serve(port: int = DEFAULT_PORT, admin_dir: Path | None = None, db_path: Path | None = None,
          site_json: Path | None = None) -> None:
    import threading

    from ..core import overlay
    from ..push.web import PushApp

    settings = build_settings(port)
    app = AdminApp(admin_dir or overlay.admin_dir(), db_path=db_path, site_json=site_json)
    # 알림 등록·시험 발송(trendsit/push). Access 검증은 이 서버가 먼저 하므로 push 쪽 authorize는 모두 허용
    app.push_app = PushApp(key_dir=app.push_dir, prefix=PUSH_PREFIX, test_payload=lambda: _latest_brief(app))  # type: ignore[attr-defined]
    threading.Thread(target=_warm, args=(app,), daemon=True).start()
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
