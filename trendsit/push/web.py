"""구독 등록 요청 처리기. 서버 종류와 무관한 `PushApp.handle(method, path, headers, body)` 하나와,
표준 라이브러리 http.server에 붙이는 얇은 어댑터(`make_handler`, 로컬 확인용 `serve`).

경로(prefix 기본 `/admin/push`):
- 관리(Cloudflare Access 뒤, `authorize`로 한 번 더 막을 수 있음)
  GET  {p}/                 등록·기기 목록·시험 발송·코드 발급 화면
  GET  {p}/app.js           화면 스크립트
  GET  {p}/api/subscriptions 기기 목록(endpoint는 id와 호스트만)
  POST {p}/api/subscribe    {"subscription": PushSubscription.toJSON(), "label": "..."}
  POST {p}/api/unsubscribe  {"id": "..."}
  POST {p}/api/test         저장된 모든 기기에 시험 알림(가장 최근 발행 주의 실제 알림과 같은 제목·본문·주소)
  POST {p}/api/code         일회용 등록 코드 발급(이전 코드 무효)
- 코드 등록(홈 화면 앱용. Access에서 이 경로만 Bypass해야 쓸 수 있음, 설계 문서 4장)
  GET  {p}/claim/                    코드 입력 화면(홈 화면 앱의 시작 주소)
  GET  {p}/claim/app.js, manifest.webmanifest
  POST {p}/claim/                    {"code": "...", "subscription": {...}, "label": "..."}
       발급된 코드가 없거나 만료면 아무 일도 하지 않고 404. 코드는 10분·1회용·틀린 입력 5번이면 소멸

모든 POST: Content-Type application/json, 본문 4KB 이하, Origin이 있으면 Host와 같아야 함(다른 사이트에서 보낸 요청 차단).
"""

from __future__ import annotations

import hashlib
import html
import json
import mimetypes
import sys
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import push_dir
from . import send as send_mod
from .store import InvalidSubscription, Store, validate

MAX_BODY = 4096
Response = tuple[int, dict[str, str], bytes]
Sender = Callable[[dict[str, Any]], send_mod.Result]

STYLE = """
body{max-width:34rem;margin:0 auto;padding:1.25rem;font:16px/1.6 -apple-system,"Pretendard",sans-serif;color:#1c1c1e;background:#fff}
h1{font-size:1.25rem;margin:0 0 .75rem}h2{font-size:1rem;margin:1.5rem 0 .5rem}
p,li{margin:.25rem 0}.muted{color:#6b6b70;font-size:.875rem}
button{font:inherit;min-height:44px;padding:.5rem 1rem;border:1px solid #c7c7cc;border-radius:.5rem;background:#f2f2f7;color:inherit}
button.primary{background:#1c1c1e;color:#fff;border-color:#1c1c1e}
input{font:inherit;min-height:44px;padding:.25rem .5rem;border:1px solid #c7c7cc;border-radius:.5rem;width:100%;box-sizing:border-box}
ul{padding:0;list-style:none}li{display:flex;justify-content:space-between;align-items:center;gap:.5rem;border-bottom:1px solid #e5e5ea;padding:.5rem 0}
#msg{min-height:1.5rem}code{font-size:1.25rem;letter-spacing:.1em}
"""

JS = r"""// TrendsIT 알림 등록 화면(관리·코드 등록 공용). 권한 요청은 버튼을 눌렀을 때만.
"use strict";
(function () {
  var B = document.body.dataset, P = B.prefix, MODE = B.mode, KEY = B.key;
  var $ = function (id) { return document.getElementById(id); };
  function msg(t) { $("msg").textContent = t; }
  function u8(b64) {
    var s = (b64 + "===".slice((b64.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/");
    var r = atob(s), a = new Uint8Array(r.length);
    for (var i = 0; i < r.length; i++) a[i] = r.charCodeAt(i);
    return a;
  }
  function standalone() { return navigator.standalone === true || matchMedia("(display-mode: standalone)").matches; }
  function supported() { return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window; }
  function post(path, obj) {
    return fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(obj), credentials: "same-origin" })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { j.status = r.status; return j; }); });
  }
  var regP = supported() ? navigator.serviceWorker.register("/sw.js", { scope: "/" }) : null;
  function subscribe() {
    // 버튼 처리기 안에서 곧바로 권한 요청(iOS는 사용자 동작에서만 허용)
    return Notification.requestPermission().then(function (perm) {
      if (perm !== "granted") throw new Error("알림 권한 거부: 설정 → 알림에서 허용 필요");
      return regP.then(function () { return navigator.serviceWorker.ready; });
    }).then(function (reg) {
      return reg.pushManager.getSubscription().then(function (old) {
        return old ? old : reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: u8(KEY) });
      });
    }).then(function (sub) { return sub.toJSON(); });
  }
  function label() { var el = $("label"); return el && el.value ? el.value : (/iPhone|iPad/.test(navigator.userAgent) ? "iPhone" : "브라우저"); }
  if (!supported()) {
    msg(/iPhone|iPad/.test(navigator.userAgent) && !standalone()
      ? "아이폰은 Safari 공유 → 홈 화면에 추가한 앱 안에서만 알림 가능"
      : "이 브라우저는 알림 미지원");
  }

  if (MODE === "claim") {
    if (supported() && Notification.permission === "granted" && localStorage.getItem("trendsit-push") === "ok") {
      regP.then(function (r) { return r.pushManager.getSubscription(); }).then(function (s) { if (s) location.replace("/"); });
    }
    $("go").addEventListener("click", function () {
      var code = $("code").value;
      if (!supported()) return;
      msg("등록 중");
      subscribe().then(function (sub) { return post(P + "/claim/", { code: code, subscription: sub, label: label() }); })
        .then(function (j) {
          if (j.status === 201) { localStorage.setItem("trendsit-push", "ok"); msg("등록 완료. 잠시 뒤 브리핑으로 이동"); setTimeout(function () { location.replace("/"); }, 1500); }
          else msg(j.status === 404 ? "유효한 코드 없음: 관리 화면에서 새로 발급" : "코드 불일치");
        }).catch(function (e) { msg(String(e.message || e)); });
    });
    return;
  }

  function load() {
    fetch(P + "/api/subscriptions", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      var ul = $("subs"); ul.textContent = "";
      (j.subscriptions || []).forEach(function (s) {
        var li = document.createElement("li"), t = document.createElement("span"), b = document.createElement("button");
        t.textContent = s.label + " · " + s.host + " · " + s.created_at.slice(0, 10);
        b.textContent = "삭제";
        b.addEventListener("click", function () { post(P + "/api/unsubscribe", { id: s.id }).then(load); });
        li.appendChild(t); li.appendChild(b); ul.appendChild(li);
      });
      if (!ul.children.length) { var li = document.createElement("li"); li.textContent = "등록된 기기 없음"; ul.appendChild(li); }
    });
  }
  $("sub").addEventListener("click", function () {
    if (!supported()) return;
    msg("등록 중");
    subscribe().then(function (sub) { return post(P + "/api/subscribe", { subscription: sub, label: label() }); })
      .then(function (j) { msg(j.status === 201 ? "이 기기 등록 완료" : "등록 실패: " + (j.error || j.status)); load(); })
      .catch(function (e) { msg(String(e.message || e)); });
  });
  $("test").addEventListener("click", function () {
    post(P + "/api/test", {}).then(function (j) { msg(j.line || ("시험 발송 실패: " + j.status)); load(); });
  });
  $("issue").addEventListener("click", function () {
    post(P + "/api/code", {}).then(function (j) {
      $("codebox").hidden = false;
      $("codeval").textContent = j.code;
      $("codeexp").textContent = "만료 " + new Date(j.expires * 1000).toLocaleTimeString("ko-KR");
    });
  });
  load();
})();
"""


def _sub_id(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()[:12]


def register_html(mode: str, public_key: str, prefix: str = "/admin/push") -> str:
    """등록 화면 조각. mode: 'admin'(Access 로그인한 브라우저) | 'claim'(홈 화면 앱, 코드 입력)."""
    p, k = html.escape(prefix), html.escape(public_key)
    js = f"{p}/claim/app.js" if mode == "claim" else f"{p}/app.js"
    if mode == "claim":
        title = "TrendsIT 알림 켜기"
        head_extra = f'<link rel="manifest" href="{p}/claim/manifest.webmanifest">'
        body = (
            "<h1>TrendsIT 알림 켜기</h1>"
            '<p class="muted">관리 화면에서 발급한 등록 코드 입력 후 버튼. 코드는 10분, 한 번만 유효</p>'
            '<p><input id="code" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false" placeholder="ABCDE-FGHJK"></p>'
            '<p><button id="go" class="primary">알림 켜기</button></p><p id="msg" role="status"></p>'
            '<p><a href="/">브리핑으로</a></p>')
    else:
        title = "알림 기기 관리"
        head_extra = ""
        body = (
            "<h1>알림 기기 관리</h1>"
            '<p class="muted">브리핑 도착, 밤 실행 실패 때 알림</p>'
            '<p><input id="label" placeholder="기기 이름(예: Mac Safari)" maxlength="40"></p>'
            '<p><button id="sub" class="primary">이 기기 등록</button> <button id="test">시험 발송</button></p>'
            '<p id="msg" role="status"></p>'
            '<h2>등록된 기기</h2><ul id="subs"></ul>'
            "<h2>아이폰 홈 화면 앱 등록</h2>"
            f'<p class="muted">코드 발급 → 아이폰 Safari로 <a href="{p}/claim/">{p}/claim/</a> 열기 → 공유 → 홈 화면에 추가 → '
            "홈 화면 앱에서 코드 입력</p>"
            '<p><button id="issue">등록 코드 발급</button></p>'
            '<div id="codebox" hidden><p><code id="codeval"></code></p><p class="muted" id="codeexp"></p></div>')
    return (
        '<!doctype html>\n<html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta name="robots" content="noindex"><title>{title}</title>'
        '<link rel="icon" href="/favicon.ico" sizes="any"><link rel="apple-touch-icon" href="/apple-touch-icon.png">'
        f"{head_extra}<style>{STYLE}</style></head>"
        f'<body data-mode="{html.escape(mode)}" data-prefix="{p}" data-key="{k}">{body}'
        f'<script src="{js}"></script></body></html>\n')


def claim_manifest(prefix: str = "/admin/push") -> dict[str, Any]:
    """홈 화면 앱의 시작 주소를 코드 입력 화면으로(등록 뒤에는 화면이 곧바로 / 로 넘김). scope는 사이트 전체."""
    return {"id": "/", "name": "trends:IT", "short_name": "trends:IT", "lang": "ko",
            "start_url": f"{prefix}/claim/", "scope": "/", "display": "standalone",
            "background_color": "#e7e1d4", "theme_color": "#e7e1d4",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
                      {"src": "/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"}]}


class PushApp:
    def __init__(self, store: Store | None = None, *, key_dir: Path | None = None, prefix: str = "/admin/push",
                 authorize: Callable[[Mapping[str, str]], bool] | None = None, sender: Sender | None = None,
                 claim_enabled: bool = True, subject: str = send_mod.DEFAULT_SUBJECT,
                 test_payload: Callable[[], dict[str, Any] | None] | None = None):
        """authorize: 관리 경로 요청 헤더(소문자 키)를 받아 허용 여부. 붙이는 서버가 Access JWT 검증을 넣는 자리(기본: 모두 허용).
        sender: 시험 발송 함수(기본 send.send_all). claim_enabled=False면 코드 경로 전부 404.
        test_payload: 시험 알림 내용(붙이는 서버가 DB에서 가장 최근 발행 주의 브리핑 알림을 만듦). 없거나 None이면 주차 없는 브리핑 알림."""
        self.key_dir = Path(key_dir) if key_dir else push_dir()
        self.store = store or Store(self.key_dir)
        self.prefix = prefix.rstrip("/")
        self.authorize = authorize or (lambda h: True)
        self.sender = sender or (lambda data: send_mod.send_all(data, store=self.store, directory=self.key_dir, subject=subject))
        self.claim_enabled = claim_enabled
        self.test_payload = test_payload

    # ---------- 응답 ----------
    @staticmethod
    def _resp(code: int, body: bytes | str, ctype: str) -> Response:
        b = body.encode() if isinstance(body, str) else body
        h = {"Content-Type": ctype, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
             "Referrer-Policy": "same-origin", "Content-Length": str(len(b))}
        if ctype.startswith("text/html"):
            h["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; style-src 'unsafe-inline'; "
                                            "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        return code, h, b

    def _json(self, code: int, obj: Any) -> Response:
        return self._resp(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _err(self, code: int, text: str) -> Response:
        return self._json(code, {"error": text})

    def _page(self, mode: str) -> Response:
        try:
            key = send_mod.public_key(self.key_dir)
        except send_mod.KeysMissing:
            return self._err(503, "VAPID 키 없음: trendsit push keygen")
        return self._resp(200, register_html(mode, key, self.prefix), "text/html; charset=utf-8")

    # ---------- 요청 ----------
    def handles(self, path: str) -> bool:
        p = urlsplit(path).path
        return p == self.prefix or p.startswith(self.prefix + "/")

    def handle(self, method: str, path: str, headers: Mapping[str, str], body: bytes = b"") -> Response:
        h = {k.lower(): v for k, v in headers.items()}
        p = urlsplit(path).path
        rel = p[len(self.prefix):] or "/"
        if rel.startswith("/claim"):
            if not self.claim_enabled:
                return self._err(404, "없음")
            return self._claim(method, rel, h, body)
        if not self.authorize(h):
            return self._err(403, "권한 없음")
        if method == "GET":
            if rel == "/":
                return self._page("admin")
            if rel == "/app.js":
                return self._resp(200, JS, "text/javascript; charset=utf-8")
            if rel == "/api/subscriptions":
                subs = [{"id": _sub_id(s["endpoint"]), "label": s.get("label") or "기기",
                         "host": urlsplit(s["endpoint"]).hostname, "created_at": s.get("created_at", ""),
                         "last_ok_at": s.get("last_ok_at"), "last_error": s.get("last_error")}
                        for s in self.store.list()]
                return self._json(200, {"subscriptions": subs, "removed": self.store.removed_log()})
            return self._err(404, "없음")
        if method != "POST":
            return self._err(405, "메서드")
        data = self._body(h, body)
        if isinstance(data, tuple):
            return data
        if rel == "/api/subscribe":
            try:
                self.store.add(data.get("subscription"), str(data.get("label") or ""))
            except InvalidSubscription as e:
                return self._err(400, f"구독 형식: {e}")
            return self._json(201, {"ok": True})
        if rel == "/api/unsubscribe":
            target = next((s["endpoint"] for s in self.store.list() if _sub_id(s["endpoint"]) == data.get("id")), None)
            return self._json(200 if target and self.store.remove(target) else 404, {"ok": bool(target)})
        if rel == "/api/test":
            # 시험임은 알림 문구가 아니라 관리 화면에 표시한다(실기에서 실제 알림과 같은 모양을 보려고)
            try:
                data = self.test_payload() if self.test_payload else None
            except Exception:  # noqa: BLE001 - DB를 못 읽어도 시험 발송은 한다
                data = None
            if data is None:
                from .hooks import BRIEF_TITLE

                data = send_mod.payload(BRIEF_TITLE, "", "/", "test")
            res = self.sender(data)
            n = data["notification"]
            return self._json(200, {"sent": res.sent, "removed": res.removed, "failed": res.failed, "line": res.line(),
                                    "title": n["title"], "body": n["body"]})
        if rel == "/api/code":
            code, exp = self.store.issue_code()
            return self._json(200, {"code": code, "expires": int(exp)})
        return self._err(404, "없음")

    def _claim(self, method: str, rel: str, h: dict[str, str], body: bytes) -> Response:
        if method == "GET":
            if rel in ("/claim", "/claim/"):
                return self._page("claim")
            if rel == "/claim/app.js":
                return self._resp(200, JS, "text/javascript; charset=utf-8")
            if rel == "/claim/manifest.webmanifest":
                return self._resp(200, json.dumps(claim_manifest(self.prefix), ensure_ascii=False), "application/manifest+json")
            return self._err(404, "없음")
        if method != "POST" or rel not in ("/claim", "/claim/"):
            return self._err(404, "없음")
        if not self.store.code_active():  # 코드가 없으면 본문도 읽지 않는다(평소 이 경로는 아무 일도 안 함)
            return self._err(404, "없음")
        data = self._body(h, body)
        if isinstance(data, tuple):
            return data
        try:
            validate(data.get("subscription"))  # 코드를 쓰기 전에 형식 확인(형식 오류로 코드 시도 횟수를 깎지 않음)
        except InvalidSubscription as e:
            return self._err(400, f"구독 형식: {e}")
        if not self.store.claim_code(data.get("code")):
            return self._err(403, "코드 불일치")
        self.store.add(data["subscription"], str(data.get("label") or ""))
        return self._json(201, {"ok": True})

    @classmethod
    def _body(cls, h: dict[str, str], body: bytes) -> dict[str, Any] | Response:
        if not h.get("content-type", "").startswith("application/json"):
            return cls._json_static(415, {"error": "application/json만"})
        origin = h.get("origin")
        if origin and urlsplit(origin).netloc != h.get("host", ""):
            return cls._json_static(403, {"error": "다른 출처"})
        if len(body) > MAX_BODY:
            return cls._json_static(413, {"error": "본문 큼"})
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return cls._json_static(400, {"error": "JSON 아님"})
        return data if isinstance(data, dict) else cls._json_static(400, {"error": "객체 아님"})

    @classmethod
    def _json_static(cls, code: int, obj: Any) -> Response:
        return cls._resp(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")


# ---------- 표준 라이브러리 서버 어댑터 ----------
def make_handler(app: PushApp, site_dir: Path | None = None) -> type[BaseHTTPRequestHandler]:
    """app 경로는 app으로, 나머지는 site_dir 정적 파일(로컬 확인용. 운영 공개 사이트는 지금처럼 http.server 8788)."""
    root = Path(site_dir).resolve() if site_dir else None

    class Handler(BaseHTTPRequestHandler):
        server_version = "trendsit-push"

        def _send(self, r: Response, head_only: bool = False) -> None:
            code, headers, body = r
            self.send_response(code)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def _dispatch(self, method: str) -> None:
            if app.handles(self.path):
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    self._send(app._err(413, "본문 큼"))
                    return
                body = self.rfile.read(n) if n else b""
                self._send(app.handle(method, self.path, dict(self.headers.items()), body))
            elif method == "GET" and root:
                self._static()
            else:
                self._send(app._err(404, "없음"))

        def _static(self) -> None:
            rel = urlsplit(self.path).path.lstrip("/")
            f = (root / rel).resolve()
            if f.is_dir():
                f = f / "index.html"
            if root not in f.parents and f != root or not f.is_file():
                self._send(app._err(404, "없음"))
                return
            ctype = "application/manifest+json" if f.suffix == ".webmanifest" else (mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            self._send(PushApp._resp(200, f.read_bytes(), ctype))

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def log_message(self, fmt: str, *args: Any) -> None:
            print(f"{self.address_string()} {fmt % args}", file=sys.stderr)

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8793, site_dir: Path | None = None, app: PushApp | None = None) -> None:
    app = app or PushApp()
    srv = ThreadingHTTPServer((host, port), make_handler(app, site_dir))
    print(f"push 로컬 서버 http://{host}:{port}{app.prefix}/ (사이트 {site_dir or '없음'})", file=sys.stderr)
    srv.serve_forever()
