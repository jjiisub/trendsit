"""11/30 레인 S: 소스 유형 스키마, 프로브, arXiv·Hacker News 수집기. 네트워크 없이(가짜 전송, 녹화 응답)."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
import yaml

from trendsit.collect import probe as probe_mod
from trendsit.collect.fetch import Fetcher
from trendsit.collect.probe import Prober
from trendsit.collect.sites import arxiv, hackernews
from trendsit.collect.source_types import BY_ID, TYPES
from trendsit.collect.text import TextCollector
from trendsit.core import config
from trendsit.core.db import DB

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures" / "http" / "sources"
PUBLIC_IP = "93.184.216.34"
KW = config.KeywordsConfig.model_validate(yaml.safe_load((Path(__file__).parent / "fixtures" / "keywords_test.yaml")
                                                         .read_text(encoding="utf-8")))
NOW = datetime(2026, 11, 30, 3, 0, tzinfo=UTC)
ARTICLE = "<html><body><article><h1>T</h1>" + "<p>LLM 에이전트 본문 문장입니다. " * 40 + "</p></article></body></html>"


def fetcher(handler, calls=None, resolver=None):
    def wrapped(r):
        if calls is not None:
            calls.append(str(r.url))
        return handler(r)

    return Fetcher(None, use_cache=False, transport=httpx.MockTransport(wrapped),
                   resolver=resolver or (lambda h: [PUBLIC_IP]), sleep=lambda s: None)


def prober(handler, calls=None, **kw):
    return Prober(fetcher(handler, calls), sources=config.load("sources.yaml"), keywords=KW, now=NOW, **kw)


def xml(text, ctype="application/rss+xml"):
    return httpx.Response(200, headers={"content-type": ctype}, text=text)


def html(text, status=200):
    return httpx.Response(status, headers={"content-type": "text/html"}, text=text)


def rss(items: list[tuple[str, str, str, str]]) -> str:
    """(제목, 링크, 날짜 RFC822, content:encoded 본문)."""
    body = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate><description>요약 {t}</description>"
                   + (f"<content:encoded><![CDATA[{c}]]></content:encoded>" if c else "") + "</item>"
                   for t, u, d, c in items)
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            f"<channel><title>Example Blog</title>{body}</channel></rss>")


DATES = [f"{d:02d} Nov 2026 09:00:00 +0000" for d in (29, 27, 25, 20, 15, 10, 1)] + ["20 Oct 2026 09:00:00 +0000"]


def days(n):
    return [f"Mon, {d}" for d in DATES[:n]]


# ---------- 유형 스키마 ----------
def test_type_list_is_closed_and_documented():
    ids = [t.id for t in TYPES]
    assert ids == ["feed_full", "feed_link", "list_origin", "arxiv", "hackernews", "github_releases",
                   "github_trending", "youtube_channel"]
    doc = (ROOT / "docs" / "handoff" / "SOURCES_유형.md").read_text(encoding="utf-8")
    for t in ids:
        assert f"`{t}`" in doc
    assert not BY_ID["list_origin"].probe_registrable  # 사이트 파서가 필요한 유형은 프로브가 등록 가능을 내지 않음


def test_new_types_are_off_by_default_and_validated():
    a = config.TextSource(id="arxiv", name="a", kind="primary", fetch="arxiv", arxiv={"categories": ["cs.CL"]})
    h = config.TextSource(id="hn", name="h", kind="curation", fetch="hackernews", hackernews={})
    old = config.TextSource(id="o", name="o", kind="primary", fetch="feed_full", feed="https://example.com/f")
    assert not a.is_enabled and not h.is_enabled and old.is_enabled
    assert config.TextSource(id="a2", name="a", kind="primary", fetch="arxiv", enabled=True,
                             arxiv={"categories": ["cs.CL"]}).is_enabled
    assert a.arxiv.max_per_day == 15 and h.hackernews.min_points == 150 and h.hackernews.max_per_day == 10
    with pytest.raises(ValueError, match="arxiv 설정"):
        config.TextSource(id="x", name="x", kind="primary", fetch="arxiv")
    with pytest.raises(ValueError, match="feed를 쓰지 않음"):
        config.TextSource(id="x", name="x", kind="primary", fetch="arxiv", feed="https://rss.arxiv.org/rss/cs.CL",
                          arxiv={"categories": ["cs.CL"]})
    with pytest.raises(ValueError, match="hackernews 설정"):
        config.TextSource(id="x", name="x", kind="primary", fetch="feed_full", feed="https://e.com/f",
                          hackernews={})
    with pytest.raises(ValueError):
        config.TextSource(id="x", name="x", kind="primary", fetch="arxiv", arxiv={"categories": ["../etc"]})


def test_operating_sources_and_candidates_valid():
    """운영 설정의 새 유형(arxiv·hackernews)은 enabled를 적어서만 켜고(기본 꺼짐에 기대지 않음), 후보 파일은 같은 스키마로
    검증되며 전부 꺼져 있고 운영 설정과 id가 겹치지 않는다(옮긴 소스는 후보에서 지움)."""
    raw = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    assert all("enabled" in x for x in raw["text"] if x["fetch"] in config.NEW_FETCH)
    ops = config.load("sources.yaml")
    data = yaml.safe_load((ROOT / "config" / "sources.candidates.yaml").read_text(encoding="utf-8"))
    cands = [config.TextSource.model_validate(x) for x in data["text"]]
    assert all(not c.is_enabled for c in cands)
    assert not {c.id for c in cands} & {s.id for s in ops.text}


# ---------- SSRF ----------
@pytest.mark.parametrize("url", ["http://127.0.0.1/feed", "http://10.0.0.5/rss.xml", "http://169.254.169.254/latest",
                                 "http://[::1]:8788/", "file:///etc/passwd", "ftp://example.com/feed",
                                 "http://internal.example/feed"])
def test_probe_blocks_private_and_non_http_without_request(url):
    calls = []
    f = fetcher(lambda r: xml(rss([])), calls,
                resolver=lambda h: ["10.0.0.5"] if h == "internal.example" else [PUBLIC_IP])
    r = Prober(f, sources=config.load("sources.yaml"), keywords=KW, now=NOW).probe(url)
    assert not r.registrable and r.reasons[0].startswith("차단") and calls == [] and r.requests == 0


def test_probe_redirect_to_private_is_blocked():
    def handler(r):
        return httpx.Response(302, headers={"location": "http://192.168.0.1/feed"})

    r = prober(handler).probe("https://public.example/feed")
    assert not r.registrable and "차단" in r.reasons[0]


def test_probe_respects_request_cap():
    calls = []
    r = prober(lambda req: html("<html><body>" + "글 " * 300 + "</body></html>"), calls,
               max_requests=3).probe("https://blog.example/")
    assert len(calls) <= 3 + 1  # + robots.txt 1회(Fetcher 내부)
    assert any("상한" in w for w in r.warnings)


# ---------- 유형 판별 ----------
def test_feed_full_detected_with_rate():
    items = [(f"LLM 에이전트 소식 {i}", f"https://blog.example/p{i}", d, "<p>" + "본문 문장. " * 300 + "</p>")
             for i, d in enumerate(days(8))]
    r = prober(lambda req: xml(rss(items))).probe("https://blog.example/feed.xml")
    assert r.type == "feed_full" and r.registrable and r.rule == "응답 형식(RSS/Atom)"
    assert len(r.items) == 5 and all(i.has_body and i.body_from == "feed" for i in r.items)
    assert r.recent_30d == 7 and r.est_per_day == round(7 / 30, 2)
    assert r.suggested["fetch"] == "feed_full" and r.language == "ko"


def test_html_autodiscovery_feed_link_with_page_extraction():
    items = [(f"Agent post {i}", f"https://site.example/post/{i}", d, "") for i, d in enumerate(days(3))]

    def handler(req):
        p = req.url.path
        if p == "/robots.txt":
            return httpx.Response(404)
        if p == "/":
            return html('<html><head><link rel="alternate" type="application/rss+xml" href="/blog/rss">'
                        "</head><body>home</body></html>")
        if p == "/blog/rss":
            return xml(rss(items))
        return html(ARTICLE)

    r = prober(handler).probe("https://site.example/")
    assert r.type == "feed_link" and r.rule.startswith("피드 자동 발견") and r.registrable
    assert r.feed_url == "https://site.example/blog/rss"
    assert all(i.body_from == "page" and i.has_body for i in r.items) and r.body_fail_rate == 0.0
    assert r.suggested["fetch"] == "feed_summary"
    # 피드가 3건뿐(5일): 30일 기준이 아니라 담긴 기간 평균
    assert "만 담음" in r.per_day_basis


def test_feed_link_rejected_when_extraction_fails():
    items = [(f"Agent post {i}", f"https://site.example/post/{i}", d, "") for i, d in enumerate(days(5))]

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path == "/rss":
            return xml(rss(items))
        return html("<html><body><div id=app></div></body></html>")

    r = prober(handler).probe("https://site.example/rss")
    assert r.type == "feed_link" and not r.registrable and r.body_fail_rate == 1.0
    assert "본문 추출 실패율" in r.reasons[0]


def test_article_pages_blocked_by_robots():
    items = [(f"Agent post {i}", f"https://site.example/post/{i}", d, "") for i, d in enumerate(days(3))]

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, headers={"content-type": "text/plain"}, text="User-agent: *\nDisallow: /post/\n")
        return xml(rss(items))

    r = prober(handler).probe("https://site.example/feed")
    assert not r.registrable and "robots" in r.reasons[0]


def test_html_without_feed_is_rejected():
    def handler(req):
        if req.url.path == "/":
            return html("<html><body>" + "<p>회사 소개 문장입니다.</p>" * 40 + "</body></html>")
        return httpx.Response(404)

    r = prober(handler).probe("https://nofeed.example/")
    assert r.type is None and not r.registrable and "피드 없는 웹페이지" in r.reasons[0]


def test_feed_found_by_common_path_guess():
    items = [("LLM news", "https://g.example/a", days(1)[0], "<p>" + "x " * 1000 + "</p>")]

    def handler(req):
        if req.url.path == "/":
            return html("<html><body>" + "<p>본문</p>" * 100 + "</body></html>")
        if req.url.path == "/feed.xml":
            return xml(rss(items))
        return httpx.Response(404)

    r = prober(handler).probe("https://g.example/")
    assert r.type == "feed_full" and "추정" in r.rule


@pytest.mark.parametrize("page,why", [
    ('<html><head><title>Just a moment...</title></head><body><script src="/cdn-cgi/challenge-platform/x"></script>'
     '<div class="cf-chl-widget"></div></body></html>', "Cloudflare"),
    ('<html><body><div class="g-recaptcha"></div></body></html>', "reCAPTCHA"),
])
def test_challenge_pages_rejected(page, why):
    r = prober(lambda req: html(page) if req.url.path != "/robots.txt" else httpx.Response(404)).probe(
        "https://cf.example/")
    assert not r.registrable and why in r.reasons[0] and "우회하지 않음" in r.reasons[0]


def test_403_rejected_as_access_denied():
    r = prober(lambda req: httpx.Response(404) if req.url.path == "/robots.txt" else html("no", 403)).probe(
        "https://deny.example/")
    assert not r.registrable and "HTTP 403" in r.reasons[0]


def test_geeknews_rejected_without_any_request():
    calls = []
    r = prober(lambda req: html("x"), calls).probe("https://news.hada.io/")
    assert r.type == "list_origin" and r.duplicate_of == "geeknews" and not r.registrable and calls == []


def test_duplicate_of_existing_source():
    items = [("AI 기사", "https://www.aitimes.com/news/1", days(1)[0], "")]
    r = prober(lambda req: xml(rss(items)) if "rss" in req.url.path else html(ARTICLE)).probe(
        "https://www.aitimes.com/rss/allArticle.xml")
    assert r.duplicate_of == "aitimes" and not r.registrable


def test_github_repo_and_trending_patterns():
    atom = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>r</title>'
            '<entry><title>v1.0</title><link href="https://github.com/o/r/releases/tag/v1.0"/>'
            '<updated>2026-11-28T00:00:00Z</updated><content type="html">&lt;p&gt;notes&lt;/p&gt;</content></entry></feed>')
    r = prober(lambda req: xml(atom, "application/atom+xml")).probe("https://github.com/vllm-project/vllm")
    assert r.type == "github_releases" and r.registrable and r.suggested == {"github.tracked": [{"repo": "vllm-project/vllm"}]}
    dup = prober(lambda req: xml(atom, "application/atom+xml")).probe("https://github.com/openai/codex/releases")
    assert dup.duplicate_of == "github_releases" and not dup.registrable
    t = prober(lambda req: html("x")).probe("https://github.com/trending")
    assert t.type == "github_trending" and not t.registrable


def test_youtube_handle_page_discovers_channel_feed():
    cid = "UCabcdefghijklmnopqrstuv"
    feed = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015"'
            ' xmlns:media="http://search.yahoo.com/mrss/"><entry><yt:videoId>vid1</yt:videoId><title>LLM talk</title>'
            '<published>2026-11-28T00:00:00Z</published></entry></feed>')

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path == "/@chan":
            return html(f'<html><head><link rel="alternate" type="application/rss+xml" '
                        f'href="https://www.youtube.com/feeds/videos.xml?channel_id={cid}"></head></html>')
        return xml(feed, "application/atom+xml")

    r = prober(handler).probe("https://www.youtube.com/@chan")
    assert r.type == "youtube_channel" and r.registrable and r.suggested["video"]["channel_id"] == cid


# ---------- arXiv, HN 프로브 ----------
def test_arxiv_probe_falls_back_to_api_on_weekend():
    def handler(req):
        if req.url.host == "rss.arxiv.org":
            return xml((FIX / "arxiv_rss_weekend_empty.xml").read_text())
        assert req.url.host == "export.arxiv.org"
        return xml((FIX / "arxiv_api_cscl_3.xml").read_text(), "application/atom+xml")

    p = prober(handler)
    r = p.probe("https://arxiv.org/list/cs.CL/new")
    assert r.type == "arxiv" and r.registrable and r.suggested["arxiv"]["categories"] == ["cs.CL"]
    assert r.est_per_day == round(126461 / 7, 1) and len(r.items) == 3 and r.items[0].body_from == "abstract"
    assert any("주말" in w for w in r.warnings)
    assert p.fetcher.intervals["export.arxiv.org"] == 3.0  # 이용 규칙 3초에 1번


def test_arxiv_probe_without_category_rejected():
    r = prober(lambda req: xml("")).probe("https://arxiv.org/")
    assert r.type == "arxiv" and not r.registrable and "분류 코드" in r.reasons[0]


def test_hackernews_probe_uses_search_api():
    data = (FIX / "hn_algolia_20261127.json").read_text()

    def handler(req):
        if req.url.host == "hn.algolia.com":
            assert "points>=150" in req.url.params["numericFilters"]
            return httpx.Response(200, headers={"content-type": "application/json"}, text=data)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return html(ARTICLE)

    r = prober(handler).probe("https://news.ycombinator.com/")
    assert r.type == "hackernews" and r.registrable and r.est_per_day == round(29 / 7, 1)
    assert r.items and all(i.url.startswith("https://news.ycombinator.com/item?id=") for i in r.items)
    assert r.items[0].keyword_pass  # 키워드 통과 글이 먼저
    assert 0 < r.keyword_pass_rate < 1 and r.est_per_day_capped <= 10


# ---------- 정규화 ----------
def test_arxiv_rss_normalization():
    rows = arxiv.parse_rss((FIX / "arxiv_rss_weekday.xml").read_text())
    assert [r["announce_type"] for r in rows] == ["new", "new", "new", "cross", "replace"]
    a = rows[0]
    assert a["arxiv_id"] == "2611.30001" and a["url"] == "https://arxiv.org/abs/2611.30001"
    assert a["abstract"].startswith("We study LLM agents") and "Announce Type" not in a["abstract"]
    assert a["published"] == datetime(2026, 11, 26, 5, 0, tzinfo=UTC) and a["categories"] == ["cs.CL", "cs.AI"]
    assert arxiv.feed_url(["cs.CL", "cs.AI"]) == "https://rss.arxiv.org/rss/cs.CL+cs.AI"


def test_hn_hits_normalization():
    rows = hackernews.parse_hits(json.loads((FIX / "hn_algolia_20261127.json").read_text()))
    assert len(rows) == 29
    r = next(x for x in rows if x["title"].startswith("Does Task Framing"))
    assert r["url"] == f"https://news.ycombinator.com/item?id={r['hn_id']}" and r["origin_url"].startswith("http")
    assert r["points"] == 984 and r["published"].tzinfo is not None
    u = hackernews.search_url(datetime(2026, 11, 28, tzinfo=UTC), datetime(2026, 11, 29, tzinfo=UTC), 150)
    assert "tags=story" in u and "points%3E%3D150" in u


# ---------- 수집기 ----------
def _collector(tmp_path, handler, calls=None):
    return TextCollector(DB(tmp_path / "t.db"), fetcher(handler, calls), KW, config.load("link_kinds.yaml"),
                         run_id="r")


def test_arxiv_collector_new_only_capped_by_keyword_score(tmp_path):
    src = config.TextSource(id="arxiv", name="arXiv", kind="primary", fetch="arxiv", enabled=True,
                            arxiv={"categories": ["cs.CL", "cs.AI"], "max_per_day": 2})
    seen = []
    c = _collector(tmp_path, lambda req: xml((FIX / "arxiv_rss_weekday.xml").read_text()), seen)
    st = c.collect(src, date(2026, 11, 25), date(2026, 11, 27))
    assert seen == ["https://rss.arxiv.org/rss/cs.CL+cs.AI"]  # 초록 페이지·PDF는 받지 않음
    assert st.n_in_range == 3 and st.n_new == 2 and any("상한" in n for n in st.notes)
    rows = c.db.conn.execute("SELECT external_id, title, day, body_status, kind FROM items ORDER BY id").fetchall()
    titles = {r["title"] for r in rows}
    assert "Morphological Analysis of Old Norse Verb Forms" not in titles  # 키워드 점수 낮은 것이 잘림
    assert all(r["day"] == "2026-11-26" and r["body_status"] == "ok" and r["external_id"].startswith("arxiv:")
               for r in rows)
    # 다시 돌려도 상한을 넘지 않는다(이미 저장한 건수를 센다)
    st2 = c.collect(src, date(2026, 11, 25), date(2026, 11, 27))
    assert st2.n_new == 0 and c.db.conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2


def test_arxiv_collector_cross_lists_when_asked(tmp_path):
    src = config.TextSource(id="arxiv", name="arXiv", kind="primary", fetch="arxiv", enabled=True,
                            arxiv={"categories": ["cs.AI"], "announce_types": ["cross"]})
    c = _collector(tmp_path, lambda req: xml((FIX / "arxiv_rss_weekday.xml").read_text()))
    st = c.collect(src, date(2026, 11, 26), date(2026, 11, 26))
    assert st.n_new == 1


def test_hn_collector_threshold_cap_and_origin_link(tmp_path):
    data = (FIX / "hn_algolia_20261127.json").read_text()
    src = config.TextSource(id="hackernews", name="HN", kind="curation", fetch="hackernews", enabled=True,
                            hackernews={"min_points": 100, "max_per_day": 3})

    def handler(req):
        if req.url.host == "hn.algolia.com":
            nf = req.url.params["numericFilters"]
            assert "points>=100" in nf and "created_at_i>=1795791600" in nf  # 11/28 00:00 KST
            return httpx.Response(200, headers={"content-type": "application/json"}, text=data)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return html(ARTICLE)

    c = _collector(tmp_path, handler)
    st = c.collect(src, date(2026, 11, 28), date(2026, 11, 28))
    assert st.n_new == 3 and st.n_in_range == 29
    rows = c.db.conn.execute("SELECT id, url, title, meta_json, body_status FROM items").fetchall()
    assert all(r["url"].startswith("https://news.ycombinator.com/item?id=") and r["body_status"] == "ok" for r in rows)
    metas = [json.loads(r["meta_json"]) for r in rows]
    assert all("points" in m for m in metas)
    origins = c.db.conn.execute("SELECT COUNT(*) FROM links WHERE role='origin_candidate'").fetchone()[0]
    assert origins == 3  # 원문 링크는 URL 중복 연결의 열쇠
    titles = {r["title"] for r in rows}
    assert any(KW_HIT in t for t in titles for KW_HIT in ("Claude Code", "GGUF", "AI", "GPT"))


def test_hn_without_body_is_not_saved_and_next_fills_cap(tmp_path):
    """원문을 못 받은 HN 글(403·robots)은 제목·토론 링크뿐이라 저장하지 않고 건수만 남긴다. 하루 상한은 다음 순위로 채운다."""
    data = (FIX / "hn_algolia_20261127.json").read_text()
    src = config.TextSource(id="hackernews", name="HN", kind="curation", fetch="hackernews", enabled=True,
                            hackernews={"min_points": 100, "max_per_day": 3})
    pages = []

    def handler(req):
        if req.url.host == "hn.algolia.com":
            return httpx.Response(200, headers={"content-type": "application/json"}, text=data)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        pages.append(str(req.url))
        return httpx.Response(403) if len(pages) <= 2 else html(ARTICLE)  # 상위 두 글의 원문이 막힘

    c = _collector(tmp_path, handler)
    st = c.collect(src, date(2026, 11, 28), date(2026, 11, 28))
    assert st.n_no_body == 2 and st.n_new == 3 and len(pages) == 5
    assert sum(v for k, v in st.skip_reasons.items() if k.startswith("본문 없음")) == 2
    assert "본문 없음 2건 저장 안 함" in st.summary_text()
    rows = c.db.conn.execute("SELECT body_status FROM items").fetchall()
    assert len(rows) == 3 and all(r["body_status"] == "ok" for r in rows)


def test_hn_self_posts_excluded_by_default(tmp_path):
    data = json.loads((FIX / "hn_algolia_20261127.json").read_text())
    data["hits"][0]["url"] = None
    data["hits"][0]["story_text"] = "<p>Ask HN: LLM agents?</p>"
    src = config.TextSource(id="hackernews", name="HN", kind="curation", fetch="hackernews", enabled=True,
                            hackernews={"min_points": 100, "max_per_day": 100})
    c = _collector(tmp_path, lambda req: httpx.Response(200, headers={"content-type": "application/json"},
                                                        text=json.dumps(data)) if req.url.host == "hn.algolia.com"
                   else html(ARTICLE))
    st = c.collect(src, date(2026, 11, 28), date(2026, 11, 28))
    assert st.n_self_excluded == 1 and st.n_in_range == 28


def test_default_config_does_not_run_new_collectors(tmp_path):
    """후보 파일의 arxiv·hackernews를 그대로(enabled 없이) 넣어도 collect가 요청하지 않는다."""
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    cands = yaml.safe_load((cfg / "sources.candidates.yaml").read_text(encoding="utf-8"))["text"]
    new = [x for x in cands if x["fetch"] in config.NEW_FETCH]
    for x in new:
        x.pop("enabled", None)
    (cfg / "sources.yaml").write_text(yaml.safe_dump(
        {"text": new, "video": [], "github": {"trending": {"source": "github_trending_page",
                                                         "url": "https://github.com/trending?since=weekly"},
                                            "tracked": []}}, allow_unicode=True), encoding="utf-8")
    from trendsit.collect.run import collect

    calls = []
    f = fetcher(lambda req: httpx.Response(404), calls)
    res = collect(date(2026, 11, 28), date(2026, 11, 29), data_dir=tmp_path / "data", config_dir=cfg, fetcher=f,
                  keywords=KW)
    assert not any(h in u for u in calls for h in ("arxiv.org", "algolia.com"))
    assert set(res.sources) == {"github_trending", "github_releases"}
    with pytest.raises(config.ConfigError, match="꺼진 소스"):
        collect(date(2026, 11, 28), date(2026, 11, 29), only=new[0]["id"], data_dir=tmp_path / "data",
                config_dir=cfg, fetcher=f, keywords=KW)


def test_cli_json_output(monkeypatch, capsys):
    monkeypatch.setattr(probe_mod, "Fetcher", lambda *a, **k: fetcher(lambda r: httpx.Response(404)))
    code = probe_mod.main(["http://127.0.0.1/", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out[0]["registrable"] is False and out[0]["reasons"][0].startswith("차단")
