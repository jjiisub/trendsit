"""관리 서버 B단계: 화면·정적 파일·알림 장착의 인증, 코드 등록만 Access 우회, CSP(인라인 스크립트·style 속성 0), 경로 탈출."""

from __future__ import annotations

import re

import pytest

from tests.test_admin_server import Client, env  # noqa: F401 (픽스처 재사용)
from trendsit.admin.server import PAGES, UI

PAGE_PATHS = list(PAGES)


@pytest.fixture
def push_env(env, tmp_path):  # noqa: F811
    from trendsit.push.web import PushApp

    env["app"].push_app = PushApp(key_dir=tmp_path / "push", prefix="/admin/push")
    return env


@pytest.mark.parametrize("path", [*PAGE_PATHS, "/admin/static/a.js", "/admin/static/fonts.css", "/admin/api/week",
                                  "/admin/api/rank", "/admin/runs/", "/admin/push/api/subscriptions", "/admin/push/"])
def test_no_jwt_is_rejected_everywhere(push_env, path):
    c = Client(push_env["port"], None)
    status, _, _ = c.req("GET", path)
    assert status == 401


def test_only_claim_bypasses_access(push_env):
    c = Client(push_env["port"], None)
    status, _, _ = c.req("GET", "/admin/push/claim/")
    assert status in (200, 503)  # 코드 입력 화면(키가 없으면 503). 로그인 요구가 아님
    for p in ("/admin/push/claimx", "/admin/push/claim/../api/subscriptions", "/admin/push/claim%2f..%2fapi"):
        assert c.req("GET", p)[0] in (401, 404)


def test_push_writes_need_origin_and_token(push_env):
    c = push_env["c"]
    assert c.req("POST", "/admin/push/api/test", {}, write_headers=False,
                 headers={"Content-Type": "application/json"})[0] == 403
    # 같은 출처 + 토큰이면 통과(알림 모듈도 Origin과 Host를 대조하므로 운영처럼 Host를 맞춘다)
    assert c.req("POST", "/admin/push/api/code", {}, headers={"Host": "trendsit.jiseop.com"})[0] == 200


@pytest.mark.parametrize("path", PAGE_PATHS)
def test_pages_csp_and_no_inline_script_or_style(push_env, path):
    status, html, h = push_env["c"].req("GET", path)
    assert status == 200
    csp = h["content-security-policy"]
    nonce = re.search(r"'nonce-([^']+)'", csp)[1]
    assert "unsafe-inline" not in csp and "style-src 'self'" in csp and "default-src 'none'" in csp
    scripts = re.findall(r"<script([^>]*)>(.*?)</script>", html, re.S)
    assert scripts and all(f'nonce="{nonce}"' in a and 'src="/admin/static/' in a and not body.strip() for a, body in scripts)
    assert " style=" not in html


def test_ui_sources_have_no_style_attributes_or_inline_handlers():
    for f in UI.iterdir():
        if f.suffix in (".html", ".js"):
            t = f.read_text(encoding="utf-8")
            assert not re.search(r"""\sstyle=["$]""", t), f.name  # CSP style-src 'self': data-flex·data-w·data-l로
            assert not re.search(r"\son(click|load|input|submit)=", t), f.name


@pytest.mark.parametrize("path", ["/admin/static/../server.py", "/admin/static/server.py", "/admin/static/fonts/x.woff2",
                                  "/admin/runs/../../etc/passwd", "/admin/runs/%2e%2e/x"])
def test_static_paths_cannot_escape(push_env, path):
    assert push_env["c"].req("GET", path)[0] == 404


def test_runs_static_serves_only_inside(push_env, tmp_path, monkeypatch):
    import trendsit.admin.server as srv

    runs = tmp_path / "site_admin" / "runs"
    (runs / "2026-w48").mkdir(parents=True)
    (runs / "index.html").write_text("<p>runs</p>", encoding="utf-8")
    (tmp_path / "secret.html").write_text("x", encoding="utf-8")
    monkeypatch.setattr(srv, "RUNS_DIR", runs)
    # 픽스처의 Settings는 이미 만들어졌으므로 기본 폴더 대신 이 폴더를 쓰는 새 서버로 확인
    import threading
    from http.server import ThreadingHTTPServer

    from tests.test_admin_server import AUD, ORIGIN, TEAM, FakeKeys, token
    from trendsit.admin import auth

    settings = srv.Settings(auth.AccessVerifier(auth.AccessSettings(TEAM, AUD), keys=FakeKeys()), {ORIGIN}, runs_dir=runs)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(push_env["app"], settings))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        c = Client(httpd.server_address[1], token())
        assert c.req("GET", "/admin/runs/")[0] == 200
        assert c.req("GET", "/admin/runs/2026-w48/")[0] == 404  # 폴더에 index.html이 없음
    finally:
        httpd.shutdown()
        httpd.server_close()
