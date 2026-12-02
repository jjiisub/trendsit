"""5단계 알림(trendsit/push): 구독 저장·삭제, 등록 코드, 발송 호출 인자, 404·410 제거, 훅(기본 꺼짐·실패해도 발행 계속),
요청 처리기, 사이트 정적 파일. 네트워크 0(암호화 왕복은 로컬 HTTP 서버)."""

from __future__ import annotations

import base64
import json
import stat
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

from tests.test_ops import CFG, NO_CATCHUP, Fake, at
from trendsit import ops
from trendsit.core.config import OpsConfig, PushOps
from trendsit.core.db import DB
from trendsit.push import hooks, send, web
from trendsit.push.store import CODE_MAX_TRIES, MAX_SUBS, InvalidSubscription, Store, validate

ROOT = Path(__file__).resolve().parents[1]


def b64(n: int, fill: int = 4) -> str:
    return base64.urlsafe_b64encode(bytes([fill]) * n).rstrip(b"=").decode()


def sub(i: int = 1, host: str = "web.push.apple.com") -> dict:
    return {"endpoint": f"https://{host}/QX{i}", "keys": {"p256dh": b64(65), "auth": b64(16)}, "expirationTime": None}


@pytest.fixture(autouse=True)
def stub_export(monkeypatch):
    """publish의 export는 가짜(tests/test_ops.py와 같은 방식)."""
    monkeypatch.setattr(ops, "export_site", lambda db, out, with_week=None: out.write_text("{}"))


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "t.db")


@pytest.fixture
def pdir(tmp_path, monkeypatch):
    d = tmp_path / "cfg"
    monkeypatch.setenv("TRENDSIT_PUSH_DIR", str(d))
    return d


# ---------- 구독 저장소 ----------
def test_store_add_list_remove_and_dedupe(pdir):
    st = Store()
    assert st.path == pdir / "push_subscriptions.json" and st.list() == []
    st.add(sub(1), "iPhone")
    st.add(sub(2), "Mac")
    st.add(sub(1), "iPhone 새 라벨")  # 같은 endpoint는 덮어씀
    got = st.list()
    assert [s["endpoint"] for s in got] == [sub(2)["endpoint"], sub(1)["endpoint"]]
    assert got[1]["label"] == "iPhone 새 라벨" and set(got[1]) == {"endpoint", "keys", "label", "created_at"}  # expirationTime 등 버림
    assert stat.S_IMODE((pdir / "push_subscriptions.json").stat().st_mode) == 0o600
    assert st.remove(sub(2)["endpoint"]) is True and st.remove(sub(2)["endpoint"]) is False
    assert [s["endpoint"] for s in Store(pdir).list()] == [sub(1)["endpoint"]]  # 파일에 남음


def test_store_cap_keeps_newest(pdir):
    st = Store()
    for i in range(MAX_SUBS + 3):
        st.add(sub(i))
    eps = [s["endpoint"] for s in st.list()]
    assert len(eps) == MAX_SUBS and eps[-1] == sub(MAX_SUBS + 2)["endpoint"] and sub(0)["endpoint"] not in eps


@pytest.mark.parametrize("bad", [
    None, [], {"endpoint": "http://x/y", "keys": sub()["keys"]},  # https만
    {"endpoint": "https://x/y", "keys": {"p256dh": b64(64), "auth": b64(16)}},
    {"endpoint": "https://x/y", "keys": {"p256dh": b64(65), "auth": "!!"}},
    {"endpoint": "https://x/" + "a" * 2000, "keys": sub()["keys"]},
])
def test_store_rejects_bad_subscription(pdir, bad):
    with pytest.raises(InvalidSubscription):
        validate(bad)
    with pytest.raises(InvalidSubscription):
        Store().add(bad)
    assert Store().list() == []


def test_broken_file_is_moved_aside(pdir):
    pdir.mkdir()
    (pdir / "push_subscriptions.json").write_text("{깨짐")
    st = Store()
    st.add(sub(1))
    assert len(st.list()) == 1 and list(pdir.glob("push_subscriptions.json.broken-*"))


# ---------- 일회용 등록 코드 ----------
def test_code_single_use_expiry_and_tries(pdir):
    st = Store()
    assert not st.code_active() and st.claim_code("ABCDE-FGHJK") is False
    code, exp = st.issue_code(now=1000.0)
    assert len(code) == 11 and code[5] == "-" and exp == 1600.0
    assert code not in (pdir / "push_codes.json").read_text()  # 해시만 저장
    assert st.claim_code(code.lower().replace("-", " "), now=1001.0) is True  # 대소문자·구분자 무시
    assert st.claim_code(code, now=1002.0) is False  # 1회용
    code, _ = st.issue_code(now=2000.0)
    assert st.claim_code(code, now=2601.0) is False and not st.code_active(now=2000.0)  # 만료되면 소멸
    code, _ = st.issue_code(now=3000.0)
    for _ in range(CODE_MAX_TRIES):
        assert st.claim_code("WRONG-WRONG", now=3001.0) is False
    assert st.claim_code(code, now=3002.0) is False  # 틀린 입력 5번이면 맞는 코드도 소멸
    old, _ = st.issue_code(now=4000.0)
    new, _ = st.issue_code(now=4001.0)
    assert st.claim_code(old, now=4002.0) is False and st.claim_code(new, now=4002.0) is True  # 새 발급이 이전 코드 무효


# ---------- 발송 ----------
class Resp:
    def __init__(self, code):
        self.status_code = code


class PushErr(Exception):
    def __init__(self, code):
        super().__init__(f"Push failed: {code}")
        self.response = Resp(code)


def keyed(pdir):
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / send.PRIVATE_FILE).write_text("가짜 PEM")
    return pdir


def test_send_call_arguments(pdir):
    st = Store()
    st.add(sub(1), "iPhone")
    keyed(pdir)
    calls = []
    res = send.send_all(send.payload("TrendsIT 2026-W48", "새 주간 브리핑 발행", "/week/2026-w48/", "week-2026-W48"),
                        subject="mailto:me@example.com", webpush=lambda **kw: calls.append(kw))
    assert res.sent == 1 and res.failed == [] and res.removed == 0
    kw = calls[0]
    assert kw["subscription_info"] == {"endpoint": sub(1)["endpoint"], "keys": sub(1)["keys"]}
    assert kw["vapid_private_key"] == str(pdir / send.PRIVATE_FILE) and kw["vapid_claims"] == {"sub": "mailto:me@example.com"}
    assert kw["ttl"] == 86400 and kw["headers"] == {"Urgency": "normal"} and kw["timeout"] == 10.0
    data = json.loads(kw["data"])
    assert data == {"web_push": 8030, "notification": {"title": "TrendsIT 2026-W48", "body": "새 주간 브리핑 발행",
                                                       "navigate": "https://trendsit.jiseop.com/week/2026-w48/", "tag": "week-2026-W48"}}


def test_payload_only_site_paths():
    assert send.payload("t", "b", "https://evil.example/")["notification"]["navigate"] == "https://trendsit.jiseop.com/"
    assert send.payload("t", "b", "//evil.example/")["notification"]["navigate"] == "https://trendsit.jiseop.com/"


def test_send_removes_404_410_keeps_others(pdir):
    st = Store()
    for i, host in enumerate(["a.example", "b.example", "c.example", "d.example"]):
        st.add(sub(i, host))
    keyed(pdir)
    codes = {"a.example": 404, "b.example": 410, "c.example": 500}

    def fake(**kw):
        host = kw["subscription_info"]["endpoint"].split("/")[2]
        if host in codes:
            raise PushErr(codes[host])

    res = send.send_all({"x": 1}, webpush=fake)
    assert (res.sent, res.removed) == (1, 2) and res.failed == ["c.example: 500"]
    assert [s["endpoint"].split("/")[2] for s in st.list()] == ["c.example", "d.example"]
    assert "만료 제거 2건" in res.line() and "실패 1건" in res.line()


def test_send_records_last_ok_failure_and_expired_log(pdir):
    """관리 화면 알림: 기기별 마지막 발송 성공·실패, 만료 정리 기록(12/1)."""
    st = Store()
    for i, host in enumerate(["ok.example", "gone.example", "err.example"]):
        st.add(sub(i, host), label=host.split(".")[0])
    keyed(pdir)
    codes = {"gone.example": 410, "err.example": 500}

    def fake(**kw):
        host = kw["subscription_info"]["endpoint"].split("/")[2]
        if host in codes:
            raise PushErr(codes[host])

    send.send_all({"x": 1}, webpush=fake)
    by = {s["label"]: s for s in st.list()}
    assert by["ok"].get("last_ok_at") and "last_error" not in by["ok"]
    assert by["err"]["last_error"]["why"] == "500" and "gone" not in by
    log = st.removed_log()
    assert [(x["label"], x["why"]) for x in log] == [("gone", "만료 410")]


def test_send_never_raises(pdir):
    st = Store()
    assert send.send_all({"x": 1}, webpush=lambda **kw: 1 / 0).sent == 0  # 구독 없음 → 호출 없음
    st.add(sub(1))
    r = send.send_all({"x": 1}, webpush=lambda **kw: None)  # 키 없음
    assert r.sent == 0 and r.failed[0].startswith("준비: KeysMissing")
    keyed(pdir)
    r = send.send_all({"x": 1}, webpush=lambda **kw: (_ for _ in ()).throw(ConnectionError("끊김")))
    assert r.sent == 0 and r.failed == ["web.push.apple.com: ConnectionError"] and len(st.list()) == 1
    r = send.send_all({"x": "가" * 2000}, webpush=lambda **kw: None)
    assert r.failed[0].startswith("준비: ValueError")


def test_keygen_files_and_no_overwrite(pdir):
    pytest.importorskip("cryptography")
    path = send.generate_keys()
    assert path == pdir / send.PRIVATE_FILE and stat.S_IMODE(path.stat().st_mode) == 0o600
    pub = send.public_key()
    assert len(base64.urlsafe_b64decode(pub + "==")) == 65 and pub[0] == "B"  # 0x04로 시작하는 압축 안 한 점
    with pytest.raises(FileExistsError):
        send.generate_keys()
    send.generate_keys(force=True)
    assert send.public_key() != pub


def test_real_encryption_roundtrip_to_local_endpoint(pdir):
    """pywebpush로 실제 암호화·VAPID 서명 → 로컬 HTTP 서버가 받은 본문을 구독자 키로 풀고 JWT 서명을 공개키로 검증."""
    pytest.importorskip("pywebpush")
    import http_ece
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    send.generate_keys()
    recv_key = ec.generate_private_key(ec.SECP256R1())
    p256dh = recv_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = b"0123456789abcdef"
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got["headers"] = {k.lower(): v for k, v in self.headers.items()}
            got["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.handle_request)
    th.start()
    ep = f"http://127.0.0.1:{srv.server_port}/push/abc"
    pdir.joinpath("push_subscriptions.json").write_text(json.dumps({"subscriptions": [{
        "endpoint": ep, "keys": {"p256dh": send._b64url(p256dh), "auth": send._b64url(auth)}, "label": "t"}]}))
    data = send.payload("이번 주 브리핑이 도착했습니다", "11월 4주차 · 토픽 17개", "/week/2026-w48/", "test")
    res = send.send_all(data, subject="https://trendsit.jiseop.com", ttl=60, urgency="high")
    th.join(5)
    srv.server_close()
    assert res.sent == 1 and res.failed == []
    h = got["headers"]
    assert h["ttl"] == "60" and h["urgency"] == "high" and h["content-encoding"] == "aes128gcm"
    plain = http_ece.decrypt(got["body"], private_key=recv_key, auth_secret=auth, version="aes128gcm")
    assert json.loads(plain) == data
    # Authorization: vapid t=<JWT>, k=<공개키>
    auth_h = h["authorization"]
    t = auth_h.split("t=")[1].split(",")[0].strip()
    k = auth_h.split("k=")[1].strip()
    assert k == send.public_key()
    head, claims, sig = t.split(".")
    pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
    c = json.loads(pad(claims))
    assert c["sub"] == "https://trendsit.jiseop.com" and c["aud"] == f"http://127.0.0.1:{srv.server_port}"
    raw = pad(sig)
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pad(k))
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:])), f"{head}.{claims}".encode(),
               ec.ECDSA(hashes.SHA256()))  # 틀리면 InvalidSignature


# ---------- 설정 ----------
def test_ops_yaml_push_defaults_off():
    cfg = OpsConfig.model_validate(yaml.safe_load((ROOT / "config" / "ops.yaml").read_text(encoding="utf-8")))
    assert cfg.push.on_publish is False and cfg.push.on_nightly_failure is False
    assert CFG.push == PushOps()  # push 칸이 없어도 기본(꺼짐)
    with pytest.raises(ValueError):
        PushOps(vapid_subject="me@example.com")
    with pytest.raises(ValueError):
        PushOps(vapid_subject="mailto: <me@example.com>")  # 애플은 공백·꺾쇠를 거부


# ---------- ops 훅 ----------
@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(hooks, "_send", lambda data, subject: (out.append((data, subject)), send.Result(sent=1))[1])
    return out


ON = PushOps(on_publish=True, on_nightly_failure=True)


def test_default_config_sends_nothing(db, tmp_path, sent):
    assert ops.weekly(db, NO_CATCHUP, now=at(2026, 10, 19, 7), runner=Fake(db), data_dir=tmp_path) == 0
    assert ops.nightly(db, CFG, now=at(2026, 10, 14), runner=Fake(db, fail={"collect"}), data_dir=tmp_path) == 1
    assert sent == []


def test_publish_success_sends_week_link(db, tmp_path, sent, capsys):
    cfg = NO_CATCHUP.model_copy(update={"push": ON})
    assert ops.weekly(db, cfg, now=at(2026, 10, 19, 7), runner=Fake(db), data_dir=tmp_path) == 0
    assert len(sent) == 1
    n = sent[0][0]["notification"]
    # 아이폰은 제목 / "from trends:IT"(iOS가 붙임) / 본문으로 보여서 제목에 워드마크를 또 쓰지 않는다(2026-12-02 실기 확인)
    assert n["title"] == "이번 주 브리핑이 도착했습니다" and n["navigate"].endswith("/week/2026-w42/") and sent[0][1] == ON.vapid_subject
    assert n["body"].startswith("10월 3주차")
    assert "알림: 알림 발송 1건" in capsys.readouterr().err


def test_publish_failure_or_weekly_failure_sends_nothing(db, tmp_path, sent):
    cfg = NO_CATCHUP.model_copy(update={"push": ON})
    assert ops.weekly(db, cfg, now=at(2026, 10, 19, 7), runner=Fake(db, fail={"weekly"}), data_dir=tmp_path) == 1
    assert sent == []


@pytest.mark.parametrize("boom", [RuntimeError("발송 터짐"), ImportError("No module named 'pywebpush'")])
def test_hook_failure_does_not_block_publish(db, tmp_path, monkeypatch, capsys, boom):
    def explode(data, subject):
        raise boom

    monkeypatch.setattr(hooks, "_send", explode)
    cfg = NO_CATCHUP.model_copy(update={"push": ON})
    assert ops.weekly(db, cfg, now=at(2026, 10, 19, 7), runner=Fake(db), data_dir=tmp_path) == 0
    assert db.conn.execute("SELECT status FROM weeks WHERE week='2026-W42'").fetchone()[0] == "published"
    row = db.conn.execute("SELECT status FROM runs WHERE kind='ops-weekly'").fetchone()
    assert row[0] == "ok"
    assert "알림 실패(무시)" in capsys.readouterr().err


def test_real_send_path_without_keys_does_not_block_publish(db, tmp_path, pdir):
    """_send를 바꾸지 않은 실제 경로: 구독은 있는데 키가 없음 → 결과 한 줄만, 발행 성공."""
    Store().add(sub(1))
    cfg = NO_CATCHUP.model_copy(update={"push": ON})
    assert ops.weekly(db, cfg, now=at(2026, 10, 19, 7), runner=Fake(db), data_dir=tmp_path) == 0
    assert db.conn.execute("SELECT status FROM weeks WHERE week='2026-W42'").fetchone()[0] == "published"


def test_nightly_failure_sends_runs_link(db, tmp_path, sent):
    cfg = CFG.model_copy(update={"push": ON})
    assert ops.nightly(db, cfg, now=at(2026, 10, 14), runner=Fake(db, fail={"collect"}), data_dir=tmp_path) == 1
    assert len(sent) == 1
    n = sent[0][0]["notification"]
    assert n["title"] == "밤 실행 실패" and n["navigate"].endswith("/runs/")
    assert n["body"] == "10/13 수집 · 수집"  # 수집일 + 실패 단계(관리 화면 이름, 2026-12-02)


def test_nightly_ok_sends_nothing_and_failure_hook_error_keeps_status(db, tmp_path, monkeypatch, sent):
    cfg = CFG.model_copy(update={"push": ON})
    assert ops.nightly(db, cfg, now=at(2026, 10, 14), runner=Fake(db), data_dir=tmp_path) == 0
    assert sent == []
    monkeypatch.setattr(hooks, "_send", lambda d, s: 1 / 0)
    assert ops.nightly(db, cfg, day=date(2026, 10, 13), now=at(2026, 10, 15), runner=Fake(db, fail={"filter"}), data_dir=tmp_path) == 1
    row = db.conn.execute("SELECT status FROM runs WHERE kind='nightly' ORDER BY rowid DESC").fetchone()
    assert row[0] == "partial"


# ---------- 요청 처리기 ----------
J = {"Content-Type": "application/json", "Host": "trendsit.jiseop.com", "Origin": "https://trendsit.jiseop.com"}


def call(app, method, path, body=None, headers=J):
    code, h, b = app.handle(method, path, headers, json.dumps(body).encode() if body is not None else b"")
    return code, h, (json.loads(b) if h["Content-Type"].startswith("application/json") else b.decode())


@pytest.fixture
def app(pdir):
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / send.PUBLIC_FILE).write_text("BPUBKEY\n")
    sent = []
    a = web.PushApp(sender=lambda data: (sent.append(data), send.Result(sent=len(Store().list())))[1])
    a.sent = sent
    return a


def test_web_admin_page_and_subscribe_flow(app):
    code, h, page = call(app, "GET", "/admin/push/")
    assert code == 200 and 'data-key="BPUBKEY"' in page and 'data-mode="admin"' in page and "script-src 'self'" in h["Content-Security-Policy"]
    assert "<script src=\"/admin/push/app.js\">" in page and "requestPermission" not in page  # 스크립트는 별도 파일
    code, h, js = call(app, "GET", "/admin/push/app.js")
    assert code == 200 and h["Content-Type"].startswith("text/javascript") and "requestPermission" in js
    assert call(app, "POST", "/admin/push/api/subscribe", {"subscription": sub(1), "label": "iPhone"})[0] == 201
    assert call(app, "POST", "/admin/push/api/subscribe", {"subscription": {"endpoint": "x"}})[0] == 400
    _, _, j = call(app, "GET", "/admin/push/api/subscriptions")
    (s,) = j["subscriptions"]
    assert s["label"] == "iPhone" and s["host"] == "web.push.apple.com" and "endpoint" not in s and "keys" not in s
    _, _, t = call(app, "POST", "/admin/push/api/test", {})
    assert t["sent"] == 1 and app.sent[0]["notification"]["title"] == "이번 주 브리핑이 도착했습니다"  # 붙인 서버가 주차를 못 주면 제목만
    assert call(app, "POST", "/admin/push/api/unsubscribe", {"id": s["id"]})[0] == 200
    assert Store().list() == []


def test_web_post_guards(app):
    url, body = "/admin/push/api/subscribe", {"subscription": sub(1)}
    assert call(app, "POST", url, body, J | {"Content-Type": "text/plain"})[0] == 415  # 단순 폼 요청 차단
    assert call(app, "POST", url, body, J | {"Origin": "https://evil.example"})[0] == 403  # 다른 출처
    code, _, _ = app.handle("POST", url, J, b"{" + b" " * 5000 + b"}")
    assert code == 413
    assert call(app, "GET", "/admin/push/nope")[0] == 404 and call(app, "DELETE", url)[0] == 405
    assert Store().list() == []


def test_web_authorize_hook(pdir):
    a = web.PushApp(authorize=lambda h: h.get("cf-access-authenticated-user-email") == "me@example.com")
    assert call(a, "GET", "/admin/push/api/subscriptions")[0] == 403
    assert call(a, "GET", "/admin/push/api/subscriptions", headers=J | {"Cf-Access-Authenticated-User-Email": "me@example.com"})[0] == 200
    # 코드 등록 경로는 authorize와 무관(Access Bypass 경로)하지만 코드가 없으면 아무 일도 안 함
    assert call(a, "POST", "/admin/push/claim/", {"code": "X", "subscription": sub(1)})[0] == 404


def test_web_claim_flow(app):
    st = Store()
    c_body = lambda code: {"code": code, "subscription": sub(7), "label": "iPhone"}  # noqa: E731
    assert call(app, "POST", "/admin/push/claim/", c_body("ABCDE-FGHJK"))[0] == 404  # 발급 전: 404, 아무것도 안 씀
    assert not (app.store.codes_path).exists()
    code, _, page = call(app, "GET", "/admin/push/claim/")
    assert code == 200 and 'data-mode="claim"' in page and 'rel="manifest" href="/admin/push/claim/manifest.webmanifest"' in page
    _, _, man = call(app, "GET", "/admin/push/claim/manifest.webmanifest")
    man = json.loads(man) if isinstance(man, str) else man
    assert man["start_url"] == "/admin/push/claim/" and man["scope"] == "/" and man["display"] == "standalone"
    _, _, j = call(app, "POST", "/admin/push/api/code", {})
    assert call(app, "POST", "/admin/push/claim/", {"code": j["code"], "subscription": {"bad": 1}})[0] == 400  # 형식 오류는 횟수 안 깎음
    assert call(app, "POST", "/admin/push/claim/", c_body("WRONG-CODE1"))[0] == 403
    assert call(app, "POST", "/admin/push/claim/", c_body(j["code"]))[0] == 201
    assert [s["label"] for s in st.list()] == ["iPhone"]
    assert call(app, "POST", "/admin/push/claim/", c_body(j["code"]))[0] == 404  # 1회용


def test_web_claim_disabled(pdir):
    a = web.PushApp(claim_enabled=False)
    Store().issue_code()
    assert call(a, "GET", "/admin/push/claim/")[0] == 404
    assert call(a, "POST", "/admin/push/claim/", {"code": "x", "subscription": sub(1)})[0] == 404


def test_web_page_without_keys_is_503(pdir):
    assert call(web.PushApp(), "GET", "/admin/push/")[0] == 503


# ---------- 사이트 정적 파일 ----------
def test_site_build_includes_pwa_files(tmp_path):
    import subprocess
    import sys

    out = tmp_path / "site"
    r = subprocess.run([sys.executable, str(ROOT / "site_src/build.py"), "--data", str(ROOT / "tests/fixtures/site/site.json"),
                        "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    man = json.loads((out / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert man["display"] == "standalone" and man["start_url"] == "/" and man["scope"] == "/"
    for icon in man["icons"]:
        assert (out / icon["src"].lstrip("/")).is_file()
    sw = (out / "sw.js").read_text(encoding="utf-8")
    assert "showNotification" in sw and "notificationclick" in sw and "addEventListener(\"fetch\"" not in sw
    pages = list(out.rglob("*.html"))
    assert pages and all('<link rel="manifest" href="/manifest.webmanifest">' in p.read_text(encoding="utf-8") for p in pages)
    # 공개 페이지의 스크립트는 인라인 paper.js 하나뿐(2026-12-01 C-4 개정)이고 서비스워커를 등록하지 않는다. 관리 화면은 스크립트 0
    texts = {p: p.read_text(encoding="utf-8") for p in pages}
    assert not any("<script src" in t or "serviceWorker" in t or t.count("<script") > 1 for t in texts.values())
    assert not any("<script" in t for p, t in texts.items() if p.relative_to(out).parts[0] in ("runs", "sources", "keywords"))


# ---------- 알림 문구: 실제 = 시험(2026-12-02 실기 확인) ----------
def _brief_db(db, week="2026-W48", shown=3, hidden=1, failed=1, no_page=1):
    """발행된 주 하나 + 현재판 토픽(보이는 것 shown개, 숨김·작성 실패·페이지 없음은 세지 않음)."""
    c = db.conn
    c.execute("INSERT INTO runs(id, kind, started_at, status) VALUES ('r1','weekly','2026-11-30T07:00','ok')")
    c.execute("INSERT INTO weeks(week, start_day, end_day, status, current_run_id) VALUES (?, '2026-11-23', '2026-11-29', 'published', 'r1')", (week,))
    rows = [("ok", 0, True)] * shown + [("ok", 1, True)] * hidden + [("failed", 0, True)] * failed + [("ok", 0, False)] * no_page
    for i, (st, hid, page) in enumerate(rows):
        c.execute("INSERT INTO topics(run_id, topic_id, week, cluster_ids_json, rank, lead, status, hidden) VALUES ('r1', ?, ?, '[]', ?, 0, ?, ?)",
                  (f"t{i}", week, i, "failed" if st == "failed" else "checked", hid))
        if page:
            c.execute("INSERT INTO topic_pages(run_id, topic_id, round, page_json) VALUES ('r1', ?, 1, '{}')", (f"t{i}",))
    c.commit()


def test_brief_payload_counts_visible_topics(db):
    _brief_db(db)
    n = hooks.brief_payload("2026-W48", db.conn)["notification"]
    assert n["title"] == "이번 주 브리핑이 도착했습니다" and n["body"] == "11월 4주차 · 토픽 3개"
    assert n["navigate"].endswith("/week/2026-w48/") and "trends:IT" not in n["title"]  # 앱 이름 줄은 iOS가 붙임
    assert hooks.brief_payload("2026-W48")["notification"]["body"] == "11월 4주차"  # 수를 못 구하면 주차만


def test_test_send_matches_real_publish_notification(db, pdir):
    """시험 알림 = 가장 최근 발행 주의 실제 알림(제목·본문·여는 주소). 시험 표시는 관리 화면 쪽(응답의 title·body)."""
    _brief_db(db)
    real = hooks.brief_payload("2026-W48", db.conn)["notification"]
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / send.PUBLIC_FILE).write_text("BPUBKEY\n")
    Store().add(sub(1))
    got = []
    a = web.PushApp(sender=lambda d: (got.append(d), send.Result(sent=1))[1], test_payload=lambda: hooks.latest_brief_payload(db.conn))
    _, _, j = call(a, "POST", "/admin/push/api/test", {})
    n = got[0]["notification"]
    assert (n["title"], n["body"], n["navigate"]) == (real["title"], real["body"], real["navigate"])
    assert (j["title"], j["body"]) == (real["title"], real["body"]) and j["sent"] == 1
    a.test_payload = lambda: 1 / 0  # DB를 못 읽어도 시험 발송은 한다(주차 없는 브리핑 알림)
    call(a, "POST", "/admin/push/api/test", {})
    assert got[1]["notification"]["title"] == "이번 주 브리핑이 도착했습니다"


def test_run_ops_restarts_admin_at_end():
    """ops 끝에 관리 서버 다시 시작(ADMIN_운영.md): 등록돼 있을 때만, 실패해도 ops 종료 코드 그대로, exec 없이 기다린 뒤."""
    s = (Path(__file__).resolve().parent.parent / "scripts" / "run_ops.sh").read_text()
    assert "exec uv run" not in s  # exec면 그 뒤 줄이 돌지 않음
    assert 'launchctl print "$svc" >/dev/null 2>&1 || return 0' in s
    assert "launchctl kickstart -k \"$svc\"" in s and "gui/$(id -u)/com.jiseop.trendsit-admin" in s
    assert "trap 'kill -TERM \"$pid\"" in s  # launchd의 SIGTERM은 ops로
    tail = s[s.index('uv run python -m trendsit ops "$job" &'):]
    assert tail.index("restart_admin") < tail.index('exit "$code"')
