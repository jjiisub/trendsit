"""소개(/about/, 2026-12-01 랜딩 이식): 기본 주소는 목록 그대로, 소개 쪽에만 실리는 CSS·스크립트, 문구 원칙, 검사기의 소개 규칙. 임시 폴더만 쓴다."""

from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "site_src"
BUILD = SRC / "build.py"
FIXTURE = ROOT / "tests" / "fixtures" / "site" / "site.json"


def build(out: Path, base: str = "/") -> None:
    r = subprocess.run([sys.executable, str(BUILD), "--data", str(FIXTURE), "--out", str(out), "--base", base], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("about") / "site"
    build(out)
    return out


def read(site: Path, rel: str) -> str:
    return (site / rel).read_text(encoding="utf-8")


def test_root_is_latest_list_and_lists_link_to_about_once(site):
    home = read(site, "index.html")
    assert "home-desk" in home and 'class="sc' not in home
    for f in [site / "index.html", *site.glob("week/*/index.html")]:
        if f.parent.name == "week":
            continue
        assert f.read_text(encoding="utf-8").count('href="/about/"') == 1, f
    assert json.loads(read(site, "manifest.webmanifest"))["start_url"] == "/"


def test_about_assets_only_on_about(site):
    about = read(site, "about/index.html")
    js = (SRC / "landing.js").read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", about, re.S)
    assert scripts == [js] and "<script src" not in about
    css = re.findall(r'href="/assets/(landing\.[0-9a-f]{10}\.css)"', about)
    assert len(css) == 1 and (site / "assets" / css[0]).is_file()
    for f in site.rglob("*.html"):
        if f.relative_to(site).as_posix() != "about/index.html":
            t = f.read_text(encoding="utf-8")
            assert "landing." not in t and "__h" not in t, f  # 목록·상세·관리 쪽 전송량은 그대로


def test_about_copy_principles(site):
    about = read(site, "about/index.html")
    stage = re.search(r'<div class="stage".*?\n</div>\n', about, re.S)[0]
    assert not re.sub(r"<[^>]+>", "", stage).strip()  # 그림 안 글자 없음
    text = re.sub(r"<script>.*?</script>|<[^>]+>", " ", about.split("<body>")[1], flags=re.S)
    assert not re.search(r"열\s*장|열\s*개|\d+\s*(?:개|장|건)", text)  # 개수 표현 없음(조작 줄의 장면 번호 n/4만)
    for s in ("매일<br>모으고", "취향대로<br>고르고", "하나로<br>엮어서", "문 앞에<br>둡니다", "이번 주<br>브리핑", "이번 주 브리핑이 도착했습니다", "지금 바로 열어 보세요", ">홈으로</a>"):
        assert s in about
    # 목록으로 가는 길(머리 "홈으로"·장면 5·끝 안내)은 모두 기본 주소, 액자 iframe은 스크립트가 채운다
    assert set(re.findall(r'<a [^>]*href="([^"#][^"]*)"', about)) == {"/"} and re.search(r"<iframe(?![^>]*src=)", about)


def test_about_one_next_arrow(site):
    """조작(12/2 사용자 결정 e) = 다음 장면 단추 하나(이름은 숨은 글자, 그림은 꺾쇠 셋 — 시작 화면과 장면 1~4에 보이는 흘러내림), 진행 점 없음.
    이전 단추·장면 이름 글자 없음(이전은 위로 밀기·↑·워드마크)."""
    about = read(site, "about/index.html")
    nav = re.search(r'<nav class="ctl".*?</nav>', about, re.S)[0]
    assert re.findall(r"<button[^>]*>(.*?)</button>", about, re.S) == ['<span class="vh">다음 장면</span><span class="chv" aria-hidden="true"><i></i><i></i><i></i></span>']
    assert nav.count("<i></i>") == 3 and "dots" not in nav and not re.sub(r"<[^>]+>|다음 장면", "", nav).strip()
    assert "이전 장면" not in about and 'class="pv"' not in about


def test_about_glyphs_in_core_font():
    import build_landing as bl  # noqa: PLC0415

    core = set((SRC / "fonts_src" / "core-hangul.txt").read_text(encoding="utf-8").strip())
    words = "".join(h + s + c for h, s, c in bl.SCENES)
    words += "".join(bl.TTL_B) + "".join(t + u for t, u in bl.TTL_D) + "이번 주 브리핑 홈으로 지금 바로 열어 보세요 이번 주 브리핑이 도착했습니다 소개"
    words += bl.lock_date(None) + "12월 7일 월요일" + bl.LOCK_TIME  # 잠금 화면 날짜·시각(숫자·콜론은 라틴 범위로 core에 있음)
    rest = {"둡", "읍"}  # 12/2 새 문구("둡니다"·"모읍니다")의 core 밖 글자 — rest 조각을 받는다. core에 넣을지는 메인 결정(넣으면 이 줄을 비운다)
    assert {c for c in words if "가" <= c <= "힣"} - rest <= core


def test_lock_date_has_month_day():
    """잠금 화면은 날짜까지("11월 30일 월요일", 12/2 사용자 — 요일만은 되돌림)"""
    import types

    import build_landing as bl  # noqa: PLC0415

    b = types.SimpleNamespace(C=types.SimpleNamespace(d={"weeks": [{"published_at": "2026-11-30T08:00:00+09:00"}]}))
    assert bl.LOCK_DATE is True
    assert bl.lock_date(b) == "11월 30일 월요일"


def test_next_arrows_point_down():
    """다음으로 가는 표시는 모두 아래 꺾쇠(12/2 fix-about2): 시작 화면 스크롤 안내·장면 5 안내·진행 표시가 같은 방향"""
    css = (SRC / "landing.css").read_text(encoding="utf-8")
    go5 = re.search(r"\.go5::before\{[^}]*\}", css).group(0)
    assert "border-right" in go5 and "border-bottom" in go5 and "border-top" not in go5
    assert "border-right" in re.search(r"\.chv i\{[^}]*\}", css).group(0)


def test_logo_motion_has_no_percent_translate():
    """사파리는 움직이는 translate의 %를 처음 크기로 한 번만 계산한다 — 글꼴이 줄어드는 로고의 이동은 px만(12/2 fix-about2, R27)"""
    css = (SRC / "landing.css").read_text(encoding="utf-8")
    for m in re.finditer(r"\.lg\{[^}]*\}", css):
        t = re.search(r"translate:([^;}]*)", m.group(0))
        assert not t or "%" not in t.group(1), m.group(0)[:120]


sys.path.insert(0, str(SRC))


def test_stage_is_deterministic():
    import build_landing as bl  # noqa: PLC0415

    a, b = bl.stage_html(), bl.stage_html()
    assert a == b and a.count('class="p ') == 30 and len(re.findall(r'class="p [^"]*\bk"', a)) == 10


def test_base_path_rewrites_about_links(tmp_path):
    out = tmp_path / "site"
    build(out, "/preview/x/")
    about = read(out, "about/index.html")
    assert 'href="/preview/x/"' in about and 'href="/preview/x/assets/landing.' in about and 'href="/"' not in about
    assert 'href="/preview/x/about/"' in read(out, "index.html")


def test_checker_about_rules(site, tmp_path):
    import check  # noqa: PLC0415

    data = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def failed(root):
        check.results.clear()
        pages = {f: check.parse(f) for f in sorted(root.rglob("*.html"))}
        with contextlib.redirect_stdout(io.StringIO()):
            check.static_checks(root, data, pages)
        return {n.split()[0] + " " + n.split()[1] for n, ok, _ in check.results if not ok}

    assert failed(site) == set()
    bad = tmp_path / "s1"
    shutil.copytree(site, bad)
    p = bad / "about" / "index.html"
    p.write_text(p.read_text(encoding="utf-8").replace("<script>", "<script>fetch('/x');"), encoding="utf-8")
    (bad / "index.html").write_text(read(bad, "index.html").replace('<a class="intro" href="/about/">소개</a>', ""), encoding="utf-8")
    assert failed(bad) == {"C-4 공개", "A-0 소개(/about/)"}
    bad3 = tmp_path / "s3"
    shutil.copytree(site, bad3)
    p = bad3 / "about" / "index.html"
    p.write_text(p.read_text(encoding="utf-8").replace('<button class="nx"', '<button class="pv" type="button"></button><button class="nx"'), encoding="utf-8")
    assert failed(bad3) == {"C-5 form·input·select·textarea"}
    bad2 = tmp_path / "s2"
    shutil.copytree(site, bad2)
    shutil.rmtree(bad2 / "about")
    (bad2 / "index.html").write_text(read(bad2, "index.html").replace('href="/about/"', 'href="/week/"'), encoding="utf-8")
    assert {"A7 페이지", "A-0 소개(/about/)", "C-4 공개"} <= failed(bad2)


def test_about_start_screen(site):
    """시작 화면(장면 0, 2026-12-02): 맨 앞 섹션 = 큰 로고(h1 하나, 워드마크와 같은 글자), 큰 로고 무대 사본은 aria-hidden,
    워드마크·Home = 시작 화면, 진행 점은 장면 1~4의 넷 그대로. 그림·글꼴 추가 전송 없음(img·새 링크 없음)."""
    about = read(site, "about/index.html")
    body = about.split("<body>")[1]
    secs = re.findall(r'<section class="sc (s\d)', body)
    assert secs == ["s0", "s1", "s2", "s3", "s4", "s5"]
    assert re.findall(r"<h1[^>]*>(.*?)</h1>", body, re.S) == ["<span>trends</span><i>:</i><b>IT</b>"]
    lg = re.search(r'<div class="lg" aria-hidden="true">(.*?)</div>', body, re.S)[1]
    assert re.sub(r"<span class=\"gw\">.*?</span>", "", lg) == "<span>trends</span><i>:</i><b>IT</b>"  # 큰 로고 = 워드마크 + ":" 자리의 톱니 둘(그림)
    assert lg.count('<svg class="gr"') == 2 and not re.sub(r"<[^>]+>", "", re.search(r'<span class="gw">(.*?)</span>', lg, re.S)[1]).strip()
    assert 'class="wm" href="#s0"' in body
    assert "<img" not in body and body.count("<svg") == 2  # 그림은 인라인 톱니 둘뿐(추가 전송 없음)
    pre = re.findall(r'<link rel="preload" href="([^"]+)"', about)
    assert len(pre) == 2 and all(h.endswith(".core.woff2") for h in pre)  # 큰 로고도 목록과 같은 글꼴 조각(추가 전송 없음)


def test_icons_paper_theme():
    """파비콘·앱 아이콘(2026-12-02): 올리브 타일 + "t:"(소개 장면 4 알림 아이콘과 같음). 옛 테마 색(흰 바탕·살구색·검정 T) 없음, ICO = 16·32·48 PNG 셋."""
    st = SRC / "static"
    for f in ("favicon.svg", "favicon-16.svg", "apple-touch-icon.svg"):
        t = (st / f).read_text(encoding="utf-8")
        assert "#4d5c2c" in t and not re.search(r"#ffd5c0|#1a1c20|#ffffff", t, re.I), f
    ico = (st / "favicon.ico").read_bytes()
    assert ico[:4] == b"\0\0\1\0" and int.from_bytes(ico[4:6], "little") == 3
    assert [ico[6 + 16 * i] for i in range(3)] == [16, 32, 48]
    for f, size in (("favicon-16.png", 16), ("favicon-32.png", 32), ("favicon-48.png", 48), ("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512), ("og-image.png", 1200)):
        b = (st / f).read_bytes()
        assert b[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(b[16:20], "big") == size, f
