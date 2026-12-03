"""관리 서버(/admin/): JWT·CSRF·입력 검증·경로, 키워드·소스 API, 시험 수집 SSRF, 별칭 영향 미리보기, 적용 대기, 되돌리기.

실제 서버(ThreadingHTTPServer, 포트 0)에 http.client로 요청한다. JWT는 테스트용 RSA 키로 서명, 네트워크 없음.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from datetime import date
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric import rsa

from trendsit.admin import auth
from trendsit.admin.api import AdminApp
from trendsit.admin.server import Settings, build_settings, make_handler
from trendsit.collect.fetch import Fetcher
from trendsit.core import config, overlay
from trendsit.core.db import DB

TEAM = "team.cloudflareaccess.com"
AUD = "aud-tag-123"
ORIGIN = "https://trendsit.jiseop.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TODAY = date(2026, 11, 30)


class FakeKeys:
    def get_signing_key_from_jwt(self, token: str) -> Any:
        return KEY.public_key()


def token(aud: str = AUD, iss: str = f"https://{TEAM}", key: Any = KEY, exp: int = 3600) -> str:
    now = int(time.time())
    return jwt.encode({"aud": [aud], "iss": iss, "iat": now, "exp": now + exp, "email": "me@example.com"}, key,
                      algorithm="RS256")


# ---------- 가짜 DB ----------
def make_db(path: Path) -> None:
    db = DB(path)
    rows = [
        (1, "simonw", "text", "MCP server for datasette", "2026-11-28", "pass", None),
        (2, "simonw", "text", "Model Context Protocol and MCP tools", "2026-11-27", "pass", None),
        (3, "openai", "text", "New MCP connector", "2026-11-29", "pass", None),
        (4, "aitimes", "text", "날씨 소식", "2026-11-29", "filtered", None),
        (5, "openai", "text", "Old MCP news", "2026-11-01", "pass", None),  # 7일 밖
    ]
    with db.conn:
        for iid, src, ch, title, day, st, summ in rows:
            db.conn.execute("INSERT INTO items(id, source_id, channel, external_id, title, day, filter_status, summary_feed) "
                            "VALUES (?,?,?,?,?,?,?,?)", (iid, src, ch, f"e{iid}", title, day, st, summ))
        db.conn.execute("INSERT INTO item_keywords VALUES (1,'mcp-tools','title'),(2,'mcp-tools','title'),"
                        "(3,'mcp-tools','title'),(5,'mcp-tools','title')")
        db.conn.execute("INSERT INTO fetch_log(source_id, day, status, n_new) VALUES ('simonw','2026-11-29','ok',2)")
        db.conn.execute("INSERT INTO runs(id, kind, started_at, status, summary_json) VALUES "
                        "('n1','nightly','2026-11-30T02:00:00+09:00','ok',?)",
                        (json.dumps({"days": ["2026-11-29"], "steps": []}),))
    db.close()


# ---------- 서버 ----------
class Client:
    def __init__(self, port: int, jwt_token: str | None):
        self.port, self.jwt = port, jwt_token
        self.csrf, self.cookie = None, None

    def req(self, method: str, path: str, body: Any = None, *, headers: dict[str, str] | None = None,
            raw: bytes | None = None, write_headers: bool = True) -> tuple[int, Any, dict[str, str]]:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h: dict[str, str] = {}
        if self.jwt:
            h[auth.JWT_HEADER] = self.jwt
        if method != "GET" and write_headers:
            h |= {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin", auth.TOKEN_HEADER: self.csrf or "",
                  "Cookie": self.cookie or "", "Content-Type": "application/json"}
        h |= headers or {}
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        text = r.read()
        hdrs = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        try:
            out = json.loads(text) if text else None
        except json.JSONDecodeError:
            out = text.decode()
        return r.status, out, hdrs

    def login(self) -> None:
        status, page, h = self.req("GET", "/admin/")
        assert status == 200
        self.csrf = page.split('name="admin-token" content="')[1].split('"')[0]
        self.cookie = h["set-cookie"].split(";")[0]


@pytest.fixture
def env(tmp_path, monkeypatch):
    adir = tmp_path / "admin"
    monkeypatch.setenv("TRENDSIT_ADMIN_DIR", str(adir))  # 테스트의 config.load가 같은 폴더를 보게
    dbp = tmp_path / "trendsit.db"
    make_db(dbp)
    calls: list[str] = []

    def transport(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        return httpx.Response(200, headers={"content-type": "application/rss+xml"}, text="<rss/>")

    def fetcher() -> Fetcher:
        return Fetcher(None, use_cache=False, transport=httpx.MockTransport(transport),
                       resolver=lambda h: ["10.0.0.7"] if h.endswith("internal.example") else ["93.184.216.34"])

    clock = [1000.0]
    app = AdminApp(adir, db_path=dbp, fetcher_factory=fetcher, today=lambda: TODAY, clock=lambda: clock[0])
    settings = Settings(auth.AccessVerifier(auth.AccessSettings(TEAM, AUD), keys=FakeKeys()), {ORIGIN})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, settings))
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    c = Client(httpd.server_address[1], token())
    c.login()
    yield {"c": c, "app": app, "dir": adir, "calls": calls, "clock": clock, "port": httpd.server_address[1]}
    httpd.shutdown()
    httpd.server_close()


# ---------- 인증 ----------
@pytest.mark.parametrize("path", ["/admin/", "/admin/api/state", "/admin", "/admin/static/site.css", "/", "/runs/"])
def test_no_jwt_is_401(env, path):
    c = Client(env["port"], None)
    assert c.req("GET", path)[0] == 401


@pytest.mark.parametrize("tok", [token(aud="other-aud"), token(iss="https://evil.cloudflareaccess.com"),
                                 token(key=OTHER_KEY), token(exp=-120), "not-a-jwt"])
def test_bad_jwt_is_403(env, tok):
    status, body, _ = Client(env["port"], tok).req("GET", "/admin/api/state")
    assert status == 403 and body == {"error": "인증 확인 실패"}


def test_start_refused_without_access_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "ACCESS_FILE", tmp_path / "none.json")
    with pytest.raises(SystemExit):
        build_settings(8790, {})


def test_access_settings_from_file(tmp_path, monkeypatch):
    f = tmp_path / "admin_access.json"
    f.write_text(json.dumps({"team_domain": TEAM, "aud": AUD}), encoding="utf-8")
    monkeypatch.setattr(auth, "ACCESS_FILE", f)
    s = build_settings(8790, {})
    assert s.verifier is not None and s.verifier.issuer == f"https://{TEAM}" and s.origins == {ORIGIN}


def test_insecure_mode_is_explicit_and_loud(capsys):
    s = build_settings(8790, {auth.NO_ACCESS_ENV: "1"})
    assert s.verifier is None and "http://127.0.0.1:8790" in s.origins and not s.secure_cookie
    assert "검증 꺼짐" in capsys.readouterr().err


def test_access_settings_from_env():
    s = auth.access_settings({"TRENDSIT_ADMIN_ACCESS_TEAM": "https://x.cloudflareaccess.com/",
                              "TRENDSIT_ADMIN_ACCESS_AUD": "a"}, path=Path("/nonexistent"))
    assert s == auth.AccessSettings("x.cloudflareaccess.com", "a")


# ---------- CSRF·형식 ----------
def test_csrf_and_origin_checks(env):
    c = env["c"]
    body = {"name": "새 키워드"}
    assert c.req("POST", "/admin/api/keywords", body, headers={"Origin": "https://evil.example"})[0] == 403
    assert c.req("POST", "/admin/api/keywords", body, headers={"Origin": ""})[0] == 403
    assert c.req("POST", "/admin/api/keywords", body, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert c.req("POST", "/admin/api/keywords", body, headers={auth.TOKEN_HEADER: "x.y"})[0] == 403
    assert c.req("POST", "/admin/api/keywords", body, headers={"Cookie": ""})[0] == 403
    forged = auth.Csrf().issue()  # 다른 서버 비밀로 서명한 토큰을 헤더·쿠키 모두에
    assert c.req("POST", "/admin/api/keywords", body,
                 headers={auth.TOKEN_HEADER: forged, "Cookie": f"__Host-trendsit_admin={forged}"})[0] == 403
    assert c.req("POST", "/admin/api/keywords", raw=b"name=x", headers={"Content-Type": "application/x-www-form-urlencoded"})[0] == 415
    assert c.req("POST", "/admin/api/keywords", raw=b"{bad", headers={})[0] == 400
    assert c.req("POST", "/admin/api/keywords", raw=b"{" + b" " * (65 * 1024) + b"}")[0] == 413
    assert not (env["dir"] / "keywords.yaml").exists()
    assert c.req("POST", "/admin/api/keywords", body)[0] == 201


def test_cookie_flags(env):
    _, _, h = env["c"].req("GET", "/admin/")
    ck = h["set-cookie"]
    assert ck.startswith("__Host-") and "HttpOnly" in ck and "Secure" in ck and "SameSite=Strict" in ck
    assert "script-src 'nonce-" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]


@pytest.mark.parametrize("path", ["/admin/../etc/passwd", "/admin/api/keywords/..%2f..", "/admin//api/state",
                                  "/admin/api/keywords/%2e%2e/preview", "/admin/static/../server.py",
                                  "/admin/api/nope", "/adminx", "/ADMIN/"])
def test_paths_outside_routes_are_404(env, path):
    status, body, _ = env["c"].req("GET", path)
    assert status == 404 and set(body) == {"error"}


def test_error_bodies_have_no_internals(env, monkeypatch):
    def boom() -> Any:
        raise RuntimeError(f"{config.ROOT}/secret path")

    monkeypatch.setattr(env["app"], "history", boom)
    status, body, h = env["c"].req("GET", "/admin/api/history")
    assert status == 500 and body == {"error": "내부 오류"}
    assert "python" not in h.get("server", "").lower()


def test_method_not_allowed(env):
    assert env["c"].req("DELETE", "/admin/api/state")[0] == 405


# ---------- 키워드 ----------
def test_keyword_list_and_add_update_disable_delete(env):
    c = env["c"]
    status, kw, _ = c.req("GET", "/admin/api/keywords")
    assert status == 200 and len(kw["keywords"]) == 13
    mcp = next(k for k in kw["keywords"] if k["id"] == "mcp-tools")
    assert mcp["managed"]["source"] == "default" and "MCP" in mcp["managed"]["aliases"]
    assert mcp["last7"] == {"matched": 3, "passed": 3}  # 7일 밖 1건 제외
    status, out, _ = c.req("POST", "/admin/api/keywords", {"name": "Hugging Face", "note": "허브 소식"})
    assert status == 201 and out["id"] == "hugging-face"
    k = next(k for k in c.req("GET", "/admin/api/keywords")[1]["keywords"] if k["id"] == "hugging-face")
    assert k["managed"]["source"] == "pending" and k["managed"]["aliases"] == ["Hugging Face"] and k["origin"] == "added"
    assert c.req("POST", "/admin/api/keywords", {"name": "hugging face"})[0] == 409  # 이름 중복(대소문자 무시)
    assert c.req("PATCH", "/admin/api/keywords/eval", {"enabled": False})[0] == 200
    assert "eval" not in {k.id for k in config.load("keywords.yaml").keywords}
    assert c.req("PUT", "/admin/api/keywords/hugging-face", {"name": "HF", "note": None})[0] == 200
    assert c.req("DELETE", "/admin/api/keywords/eval")[1]["result"] == "default"
    assert c.req("DELETE", "/admin/api/keywords/hugging-face")[1]["result"] == "deleted"
    assert c.req("DELETE", "/admin/api/keywords/agent")[0] == 409  # 사용자 항목 없음
    assert c.req("PUT", "/admin/api/keywords/nope-kw", {"name": "x"})[0] == 404


@pytest.mark.parametrize("body,fld", [
    ({}, "name"), ({"name": ""}, "name"), ({"name": "x" * 61}, "name"), ({"name": "a\nb"}, "name"),
    ({"name": 3}, "name"), ({"name": "ok", "note": "n" * 201}, "note"), ({"name": "ok", "aliases": ["x"]}, "aliases"),
    ({"name": "ok", "definition": "정의 문장을 직접 쓰기"}, "definition"), ({"name": "ok", "id": "Bad Id"}, "id"),
    ({"name": "ok", "enabled": "yes"}, "enabled"),
])
def test_keyword_validation(env, body, fld):
    status, out, _ = env["c"].req("POST", "/admin/api/keywords", body)
    assert status == 422 and out["field"] == fld


def test_alias_remove_restore_and_regenerate(env):
    c = env["c"]
    assert c.req("POST", "/admin/api/keywords/mcp-tools/remove-alias", {"alias": "없는 별칭"})[0] == 422
    assert c.req("POST", "/admin/api/keywords/mcp-tools/remove-alias", {"alias": "MCP"})[0] == 200
    assert "MCP" not in next(k for k in config.load("keywords.yaml").keywords if k.id == "mcp-tools").aliases
    assert c.req("POST", "/admin/api/keywords/mcp-tools/restore-alias", {"alias": "mcp"})[0] == 200
    assert "MCP" in next(k for k in config.load("keywords.yaml").keywords if k.id == "mcp-tools").aliases
    status, out, _ = c.req("POST", "/admin/api/keywords/agent/regenerate", {})
    assert status == 200
    k = next(k for k in c.req("GET", "/admin/api/keywords")[1]["keywords"] if k["id"] == "agent")
    assert k["managed"]["regenerate_pending"] and k["managed"]["source"] == "default"
    assert [r.id for r in overlay.expansion_requests(env["dir"])] == ["agent"]


def test_exclude(env):
    c = env["c"]
    assert c.req("PUT", "/admin/api/exclude", {"add": ["코인"]})[0] == 200
    assert "코인" in config.load("keywords.yaml").exclude
    assert c.req("PUT", "/admin/api/exclude", {"add": ["x" * 31]})[0] == 422
    assert c.req("PUT", "/admin/api/exclude", {"add": ["a"] * 101})[0] == 422


def test_alias_preview_counts_from_db(env):
    c = env["c"]
    status, p, _ = c.req("GET", "/admin/api/keywords/mcp-tools/preview")
    assert status == 200 and p["scanned"] == 4 and p["matched"] == 3 and p["remove"] is None
    status, p, _ = c.req("GET", "/admin/api/keywords/mcp-tools/preview?remove=MCP")
    r = p["remove"]
    # 1·3은 MCP로만 걸림 → 빠짐, 2는 Model Context Protocol로 남음. 둘 다 다른 키워드가 없어 통과 → 걸러짐
    assert r["lost"] == 2 and r["pass_to_filtered"] == 2
    assert {e["id"] for e in r["examples"]} == {1, 3}
    assert c.req("GET", "/admin/api/keywords/mcp-tools/preview?remove=nothing")[0] == 422
    assert not (env["dir"] / "keywords.yaml").exists()  # 미리보기는 아무것도 쓰지 않음


def test_preview_does_not_write_db(env, tmp_path):
    before = (tmp_path / "trendsit.db").read_bytes()
    env["c"].req("GET", "/admin/api/keywords/agent/preview?remove=agent")
    env["c"].req("GET", "/admin/api/state")
    assert (tmp_path / "trendsit.db").read_bytes() == before


# ---------- 적용 대기 ----------
def test_pending_apply(env, tmp_path):
    c = env["c"]
    st = c.req("GET", "/admin/api/state")[1]
    assert st["pending_apply"] is False and st["overlay"]["hash"] is None
    c.req("PATCH", "/admin/api/sources/aitimes", {"enabled": False})
    st = c.req("GET", "/admin/api/state")[1]
    assert st["pending_apply"] is True and st["counts"]["sources_on"] == st["counts"]["sources"] - 1
    db = DB(tmp_path / "trendsit.db")  # 다음 nightly가 지금 해시를 남겼다고 치면 적용 끝
    with db.conn:
        db.conn.execute("INSERT INTO runs(id, kind, started_at, status, summary_json) VALUES "
                        "('n2','nightly','2026-12-01T02:00:00+09:00','ok',?)",
                        (json.dumps({"days": ["2026-11-30"], "config_overlay": overlay.status(env["dir"])}),))
        db.conn.execute("INSERT INTO runs(id, kind, started_at, status, summary_json) VALUES "  # 범위 없는 nightly는 무시
                        "('n3','nightly','2026-12-01T07:00:00+09:00','ok',?)", (json.dumps({"days": []}),))
    db.close()
    st = c.req("GET", "/admin/api/state")[1]
    assert st["pending_apply"] is False and st["applied"]["run_id"] == "n2"


# ---------- 소스 ----------
def test_sources_list_patch(env):
    c = env["c"]
    rows = {s["id"]: s for s in c.req("GET", "/admin/api/sources")[1]["sources"]}
    assert rows["simonw"]["last7"] == 2 and rows["simonw"]["last_fetch"]["status"] == "ok"
    assert rows["github_releases"]["fixed"]
    assert c.req("PATCH", "/admin/api/sources/openai", {"priority": "high", "enabled": False})[0] == 200
    s = next(x for x in config.load("sources.yaml").text if x.id == "openai")
    assert s.priority == "high" and not s.is_enabled
    assert c.req("PATCH", "/admin/api/sources/openai", {"priority": "top"})[0] == 422
    assert c.req("PATCH", "/admin/api/sources/openai", {"options": {"arxiv": {"max_per_day": 3}}})[0] == 422
    assert c.req("PATCH", "/admin/api/sources/openai", {"options": {"request_interval_s": 0}})[0] == 422  # 검증 1~60
    assert c.req("PATCH", "/admin/api/sources/openai", {"options": {"request_interval_s": 3}})[0] == 200
    assert c.req("PATCH", "/admin/api/sources/github_trending", {"enabled": False})[0] == 422
    assert c.req("PATCH", "/admin/api/sources/nope", {"enabled": False})[0] == 404
    assert c.req("DELETE", "/admin/api/sources/openai")[0] == 409


@pytest.mark.parametrize("url", ["http://127.0.0.1/feed", "http://10.0.0.5/rss.xml", "http://169.254.169.254/latest",
                                 "http://[::1]/", "https://feed.internal.example/rss"])
def test_probe_ssrf_blocked_without_request(env, url):
    status, out, _ = env["c"].req("POST", "/admin/api/sources/probe", {"url": url})
    assert status == 200 and not out["result"]["registrable"] and out["result"]["reasons"][0].startswith("차단")
    assert env["calls"] == []
    env["clock"][0] += 10


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.example/feed", "http://x.example:8788/feed",
                                 "http://user:pw@x.example/feed", "http://x.example/a b", "x" * 2001, 5])
def test_probe_input_rejected(env, url):
    assert env["c"].req("POST", "/admin/api/sources/probe", {"url": url})[0] == 422
    assert env["calls"] == []


def test_probe_rate_limit(env):
    c = env["c"]
    assert c.req("POST", "/admin/api/sources/probe", {"url": "http://127.0.0.1/a"})[0] == 200
    status, out, _ = c.req("POST", "/admin/api/sources/probe", {"url": "http://127.0.0.1/b"})
    assert status == 429 and out["retry_after"] > 0


class FakeResult:
    def __init__(self, suggested: dict[str, Any] | None, registrable: bool = True):
        self.suggested, self.registrable, self.reasons = suggested, registrable, [] if registrable else ["피드 없음"]


def test_add_source_from_probe(env):
    c, app = env["c"], env["app"]
    app._probes["p1"] = (1e12, FakeResult({"id": "hf_blog", "name": "Hugging Face Blog", "kind": "primary",
                                            "feed": "https://huggingface.co/blog/feed.xml", "fetch": "feed_summary",
                                            "backfill": {"method": "rss_only"}}))
    # 운영 설정에 없는 id여야 함(hackernews는 12/2 운영 sources.yaml에 등록되어 409가 됨)
    app._probes["p2"] = (1e12, FakeResult({"id": "hn_probe", "name": "Hacker News", "kind": "curation",
                                            "fetch": "hackernews", "hackernews": {"min_points": 150, "max_per_day": 10}}))
    app._probes["p3"] = (1e12, FakeResult(None, registrable=False))
    app._probes["p4"] = (1e12, FakeResult({"github.tracked": [{"repo": "huggingface/transformers"}]}))
    app._probes["old"] = (0.0, FakeResult({"id": "x"}))
    assert c.req("POST", "/admin/api/sources", {"probe_id": "old"})[0] == 410
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p3"})[0] == 422
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p1", "id": "openai"})[0] == 409
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p1", "kind": "blog"})[0] == 422
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p1"})[0] == 201
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p1"})[0] == 410  # 한 번 쓰면 끝
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p2", "options": {"hackernews": {"min_points": 5}}})[0] == 422
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p2", "options": {"hackernews": {"min_points": 300}}})[0] == 201
    assert c.req("POST", "/admin/api/sources", {"probe_id": "p4"})[0] == 201
    s = config.load("sources.yaml")
    by = {x.id: x for x in s.text}
    assert by["hf_blog"].is_enabled and by["hn_probe"].is_enabled and by["hn_probe"].hackernews.min_points == 300
    assert "huggingface/transformers" in {t.repo for t in s.github.tracked}
    assert c.req("DELETE", "/admin/api/sources/hf_blog")[0] == 200
    assert "hf_blog" not in {x.id for x in config.load("sources.yaml").text}


# ---------- 이력·되돌리기 ----------
def test_history_and_revert(env):
    c = env["c"]
    c.req("PATCH", "/admin/api/keywords/agent", {"enabled": False})
    c.req("PATCH", "/admin/api/keywords/eval", {"enabled": False})
    hist = c.req("GET", "/admin/api/history")[1]["history"]
    assert [h["action"] for h in hist] == ["키워드 수정 eval", "키워드 수정 agent"]
    assert c.req("POST", "/admin/api/revert", {"id": hist[0]["id"]})[0] == 200  # eval 끄기 전으로
    ids = {k.id for k in config.load("keywords.yaml").keywords}
    assert "eval" in ids and "agent" not in ids
    assert c.req("POST", "/admin/api/revert", {"id": hist[1]["id"]})[0] == 200  # 파일이 없던 때로
    assert not (env["dir"] / "keywords.yaml").exists()
    assert c.req("POST", "/admin/api/revert", {"id": "../../etc"})[0] == 404


def test_broken_overlay_state_still_answers(env):
    (env["dir"]).mkdir(exist_ok=True)
    (env["dir"] / "keywords.yaml").write_text("keywords: [", encoding="utf-8")
    status, st, _ = env["c"].req("GET", "/admin/api/state")
    assert status == 200 and st["overlay"]["errors"] and st["counts"] is None
    assert env["c"].req("GET", "/admin/api/keywords")[0] == 409


def test_history_keeps_last_n(tmp_path):
    from trendsit.admin.store import Store

    s = Store(tmp_path, keep=3)
    for i in range(5):
        with s.locked():
            s.write("keywords.yaml", overlay.UserKeywords(keywords={f"k{i}": overlay.UserKeyword(name=f"n{i}")}), f"a{i}")
    assert [h["action"] for h in s.history()] == ["a4", "a3", "a2"]
    assert len(list((tmp_path / "history").glob("*.yaml"))) == 3
    assert yaml.safe_load((tmp_path / "keywords.yaml").read_text())["keywords"] == {"k4": {"name": "n4"}}


# ---------- 속도: 정적 캐시·파싱 캐시 ----------
def test_static_assets_versioned_and_cached(env):
    c = env["c"]
    status, page, h = c.req("GET", "/admin/")
    assert status == 200 and h["cache-control"] == "no-store"
    assert "nonce-" in h["content-security-policy"]
    for ref in ("/admin/static/admin.css?v=", "/admin/static/site.css?v=", "/admin/static/fonts.css?v=",
                "/admin/static/a.js?v=", "/admin/static/home.js?v="):
        assert ref in page
    css = page.split('href="/admin/static/admin.css')[1].split('"')[0]
    _, _, h = c.req("GET", "/admin/static/admin.css" + css)
    assert h["cache-control"] == "private, max-age=31536000, immutable" and h["x-content-type-options"] == "nosniff"
    assert c.req("GET", "/admin/static/admin.css")[2]["cache-control"] == "no-store"  # 버전 없는 주소는 그대로
    _, fcss, _ = c.req("GET", "/admin/static/fonts.css?v=1")
    font = fcss.split('url("')[1].split('"')[0]
    assert "?v=" in font
    conn = http.client.HTTPConnection("127.0.0.1", env["port"], timeout=10)  # 글꼴은 이진이라 Client.req 대신
    conn.request("GET", "/admin/static/" + font, headers={auth.JWT_HEADER: c.jwt})
    r = conn.getresponse()
    r.read()
    conn.close()
    assert r.status == 200 and r.getheader("Cache-Control") == "private, max-age=31536000, immutable"
    assert c.req("GET", "/admin/api/state")[2]["cache-control"] == "no-store"
    assert c.req("GET", "/admin/static/nope.js?v=1")[0] == 404


def test_yaml_cache_sees_same_size_rewrite(tmp_path):
    import os

    p = tmp_path / "x.yaml"
    p.write_text("a: 1\n", encoding="utf-8")
    first = overlay.load_yaml(p)
    first["a"] = 99  # 돌려준 값을 고쳐도 캐시는 그대로
    assert overlay.load_yaml(p) == {"a": 1}
    st = p.stat()
    p.write_text("a: 2\n", encoding="utf-8")  # 크기·수정 시각까지 같아도 내용으로 무효화
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert overlay.load_yaml(p) == {"a": 2}


def test_reads_after_write_are_fresh(env):
    c = env["c"]
    before = c.req("GET", "/admin/api/pending")[1]["pending"]
    c.req("GET", "/admin/api/state")
    assert c.req("POST", "/admin/api/keywords", {"name": "Hugging Face"})[0] == 201
    assert c.req("GET", "/admin/api/pending")[1]["pending"] != before
    assert "hugging-face" in {k["id"] for k in c.req("GET", "/admin/api/keywords")[1]["keywords"]}
