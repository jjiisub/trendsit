"""소스 프로브: 주소 하나를 규칙만으로 유형 판별 → 최근 항목 최대 5건 시험 수집 → 등록 가능 여부.

LLM을 부르지 않고 DB에 쓰지 않는다. 요청은 모두 safe_fetch(Fetcher)로: http/https만, 사설·루프백 주소 차단(SSRF),
리다이렉트마다 재검사(최대 5회), 응답 5MB·읽기 15초 상한, 같은 도메인 1초 간격(arXiv는 3초), 글 페이지는 robots.txt.
프로브 전체에도 시간 상한(기본 90초)과 요청 수 상한(기본 25)을 둔다. 판별 규칙 순서:
  1. 주소 패턴(arXiv, Hacker News, GeekNews, GitHub, YouTube)
  2. 응답 형식(RSS/Atom이면 피드)
  3. HTML이면 <link rel="alternate" type="application/rss+xml|atom+xml"> 자동 발견, 없으면 흔한 피드 경로 몇 개
  4. 어느 것에도 안 맞으면 거절(피드 없는 웹페이지는 지원 유형 밖)

    python -m trendsit.collect.probe <url> [--json] [--items 5]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import trafilatura

from ..core import config
from .fetch import FetchBlocked, Fetcher, FetchResult
from .keywords import KeywordMatcher
from .links import host_of
from .sites import arxiv as arxiv_site
from .sites import hackernews as hn_site
from .sites.common import KST, doc
from .text import MIN_BODY, SourceFailed, parse_feed
from .youtube import parse_channel_rss

GUESS_PATHS = ("/feed", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml", "/rss")
FULL_RATIO = 0.6  # 최근 항목 중 피드 본문이 FULL_MIN_CHARS 이상인 비율이 이 이상이면 feed_full
FULL_MIN_CHARS = 1500  # 300~1,200자 발췌만 주는 피드(NVIDIA, ZDNet 실측)를 전문으로 오인하지 않게
MAX_FAIL_RATE = 0.4  # 본문을 링크에서 뽑는 유형에서 실패율이 이보다 높으면 등록 불가
DEADLINE_S = 90.0
MAX_REQUESTS = 25
BLOCK_SIGNS = (("cf-chl", "Cloudflare 확인 화면"), ("challenges.cloudflare.com", "Cloudflare Turnstile"),
               ("Just a moment...", "Cloudflare 확인 화면"), ("g-recaptcha", "reCAPTCHA"), ("hcaptcha", "hCaptcha"),
               ("Attention Required!", "Cloudflare 차단"))
JS_SIGNS = ("enable javascript", "javascript is required", "javascript를 활성화", "requires javascript")


@dataclass
class ProbeItem:
    title: str | None
    url: str
    published: str | None
    body_chars: int = 0
    has_body: bool = False
    body_from: str | None = None  # feed | page | abstract | self_text | none
    keyword_pass: bool = False
    error: str | None = None


@dataclass
class ProbeResult:
    input_url: str
    type: str | None = None
    rule: str | None = None  # 판별 근거
    registrable: bool = False
    reasons: list[str] = field(default_factory=list)  # 등록 불가 이유(있으면 registrable=False)
    warnings: list[str] = field(default_factory=list)
    final_url: str | None = None
    feed_url: str | None = None
    language: str | None = None
    items: list[ProbeItem] = field(default_factory=list)
    feed_entries: int = 0
    recent_30d: int | None = None
    est_per_day: float | None = None  # 소스가 내는 양(상한 적용 전)
    est_per_day_capped: float | None = None  # 유형별 상한·문턱 적용 뒤 하루 저장 예상
    per_day_basis: str | None = None
    keyword_pass_rate: float | None = None  # 피드 전체(또는 표본)의 제목+요약 키워드 통과 비율
    body_fail_rate: float | None = None
    duplicate_of: str | None = None
    suggested: dict[str, Any] | None = None  # sources.yaml에 붙일 모양
    requests: int = 0
    elapsed_s: float = 0.0

    def reject(self, why: str) -> ProbeResult:
        self.reasons.append(why)
        self.registrable = False
        return self


class Prober:
    def __init__(self, fetcher: Fetcher | None = None, *, sources: config.SourcesConfig | None = None,
                 keywords: config.KeywordsConfig | None = None, max_items: int = 5, deadline_s: float = DEADLINE_S,
                 max_requests: int = MAX_REQUESTS, now: datetime | None = None,
                 clock: Any = time.monotonic):
        self.fetcher = fetcher or Fetcher(None, use_cache=False)  # 캐시도 쓰지 않는다(디스크 쓰기 없음)
        self.sources = sources if sources is not None else config.load("sources.yaml")
        self.matcher = KeywordMatcher(keywords or config.load("keywords.yaml"))
        self.max_items = max_items
        self.deadline_s, self.max_requests = deadline_s, max_requests
        self.now = now or datetime.now(UTC)
        self.clock = clock
        self._t0 = 0.0
        self._n = 0

    # ---------- 공통 ----------
    def _budget_left(self) -> bool:
        return self._n < self.max_requests and self.clock() - self._t0 < self.deadline_s

    def _get(self, url: str, kind: str, r: ProbeResult) -> FetchResult | None:
        if not self._budget_left():
            if "프로브 시간·요청 상한에 닿아 일부만 확인" not in r.warnings:
                r.warnings.append("프로브 시간·요청 상한에 닿아 일부만 확인")
            return None
        self._n += 1
        return self.fetcher.fetch(url, kind=kind)  # type: ignore[arg-type]

    def probe(self, url: str) -> ProbeResult:
        self._t0, self._n = self.clock(), 0
        r = ProbeResult(input_url=url)
        try:
            self.fetcher._check_url(url)  # 무엇을 하든 먼저 SSRF 검사(패턴 판별만 하는 유형도)
        except FetchBlocked as e:
            return self._done(r.reject(f"차단: {e}"))
        try:
            self._route(url, r)
        except SourceFailed as e:
            r.reject(str(e))
        if r.reasons:
            r.registrable = False
        return self._done(r)

    def _done(self, r: ProbeResult) -> ProbeResult:
        r.requests = self._n
        r.elapsed_s = round(self.clock() - self._t0, 1)
        return r

    def _route(self, url: str, r: ProbeResult) -> None:
        parts = urlsplit(url)
        host = host_of(url)
        path = parts.path
        if host.endswith("arxiv.org"):
            return self._arxiv(url, r)
        if host in ("news.ycombinator.com", "hn.algolia.com", "hacker-news.firebaseio.com"):
            return self._hackernews(r)
        if host == "news.hada.io" or host.endswith(".news.hada.io"):
            r.type, r.rule = "list_origin", "주소 패턴 news.hada.io"
            r.duplicate_of = "geeknews"
            r.reject("이미 등록된 소스(geeknews). RSS·상세 페이지·메인 화면을 쓰지 않는 규칙(S1 Q1, Q5)이라 시험 수집도 하지 않음")
            return None
        if host == "github.com":
            seg = [s for s in path.split("/") if s]
            if seg and seg[0] == "trending":
                r.type, r.rule = "github_trending", "주소 패턴 github.com/trending"
                r.duplicate_of = "github_trending"
                r.reject("GitHub 트렌딩은 하나만 둔다(이미 github.trending에 있음)")
                return None
            if len(seg) >= 2:
                return self._github_releases(f"{seg[0]}/{seg[1]}", r)
        if host in ("youtube.com", "m.youtube.com"):
            cid = parse_qs(parts.query).get("channel_id", [None])[0]
            m = re.match(r"^/channel/(UC[\w-]{22})", path)
            if cid or m:
                return self._youtube(cid or m.group(1), r, rule="주소 패턴(채널 id)")  # type: ignore[union-attr]
        return self._generic(url, r)

    # ---------- 일반: 피드 또는 HTML ----------
    def _generic(self, url: str, r: ProbeResult) -> None:
        looks_feed = bool(re.search(r"(rss|atom|feed|\.xml)(\b|$)", url, re.I))
        res = self._get(url, "feed" if looks_feed else "page", r)
        if res is None:
            return None
        r.final_url = res.final_url
        if not res.ok:
            return self._fetch_reject(res, r)
        if self._is_feed(res):
            r.rule = "응답 형식(RSS/Atom)"
            return self._feed(res, r)
        if not (res.content_type or "").startswith(("text/html", "application/xhtml")):
            return r.reject(f"지원하지 않는 응답 형식: {res.content_type}") and None
        html = res.text or ""
        block = self._blocked(html)
        if block:
            return r.reject(f"{block}(우회하지 않음)") and None
        found = self._discover(html, res.final_url)
        yt = next((f for f in found if "youtube.com/feeds/videos.xml" in f), None)
        if yt:
            cid = parse_qs(urlsplit(yt).query).get("channel_id", [None])[0]
            if cid:
                return self._youtube(cid, r, rule="페이지의 rel=alternate 피드(유튜브 채널)")
        for f in found[:3]:
            fres = self._get(f, "feed", r)
            if fres is not None and fres.ok and self._is_feed(fres):
                r.rule = "피드 자동 발견(<link rel=alternate>)"
                return self._feed(fres, r)
        origin = f"{urlsplit(res.final_url).scheme}://{urlsplit(res.final_url).netloc}"
        base = res.final_url.rstrip("/")
        guesses = list(dict.fromkeys([base + p for p in GUESS_PATHS] + [origin + p for p in GUESS_PATHS]))
        for g in guesses[:8]:
            gres = self._get(g, "feed", r)
            if gres is not None and gres.ok and self._is_feed(gres):
                r.rule = f"흔한 피드 경로 추정({urlsplit(g).path})"
                r.warnings.append("페이지에 피드 링크가 없어 경로를 추정해 찾음. 사이트 전체 피드인지 확인")
                return self._feed(gres, r)
        text = " ".join(doc(html).text_content().split()) if html.strip() else ""
        if len(text) < 200 or any(s in html.lower() for s in JS_SIGNS):
            return r.reject("피드가 없고 본문이 거의 비어 있음: JS 렌더링 필요로 보임(지원 유형 밖)") and None
        if re.search(r"<input[^>]+type=[\"']password", html, re.I):
            return r.reject("로그인 화면(지원 유형 밖)") and None
        r.reject("피드 없는 웹페이지: 지원 유형 밖(목록 셀렉터 방식은 아직 없음, 등록 때 LLM 1회 방식은 후속)")
        return None

    def _fetch_reject(self, res: FetchResult, r: ProbeResult) -> None:
        err = res.error or "응답 없음"
        if err.startswith("robots.txt"):
            r.reject(f"robots 차단: {err}")
        elif res.status in (401, 403):
            r.reject(f"접근 거부 HTTP {res.status}(로그인·봇 차단 가능, 우회하지 않음)")
        elif err.startswith("차단"):
            r.reject(err)
        else:
            r.reject(f"가져오기 실패: {err}")

    @staticmethod
    def _is_feed(res: FetchResult) -> bool:
        head = (res.text or "")[:1000].lstrip().lower()
        return "<rss" in head or "<feed" in head or "<rdf:rdf" in head

    @staticmethod
    def _blocked(html: str) -> str | None:
        for sign, name in BLOCK_SIGNS:
            if sign in html:
                return name
        return None

    @staticmethod
    def _discover(html: str, base: str) -> list[str]:
        try:
            tree = doc(html)
        except Exception:  # noqa: BLE001 - 깨진 HTML
            return []
        out = []
        for link in tree.xpath("//link[@rel='alternate'][@href]"):
            t = (link.get("type") or "").lower()
            if t in ("application/rss+xml", "application/atom+xml"):
                out.append(urljoin(base, link.get("href")))
        return list(dict.fromkeys(out))

    # ---------- 피드 ----------
    def _feed(self, res: FetchResult, r: ProbeResult) -> None:
        r.feed_url = res.final_url
        entries = parse_feed(res.text or "")
        r.feed_entries = len(entries)
        if not entries:
            return r.reject("피드에 항목이 없음") and None
        entries.sort(key=lambda c: c.published or datetime.min.replace(tzinfo=UTC), reverse=True)
        self._rates(r, [c.published for c in entries])
        r.language = _lang(" ".join(c.title or "" for c in entries[:20]))
        r.keyword_pass_rate = _ratio(self.matcher.match(c.title, c.summary).filter_status == "pass" for c in entries)
        recent = entries[: self.max_items]
        full = [c for c in recent if c.content_html and len(_text(c.content_html)) >= FULL_MIN_CHARS]
        if len(full) >= FULL_RATIO * len(recent):
            r.type = "feed_full"
            for c in recent:
                t = _text(c.content_html or "")
                r.items.append(ProbeItem(c.title, c.url, _iso(c.published), len(t), len(t) >= MIN_BODY, "feed",
                                         self._kw(c.title, c.summary, t)))
            fetch = "feed_full"
        else:
            r.type = "feed_link"
            fetch = "feed_summary" if any(c.summary for c in recent) else "feed_title"
            if sum(len(c.summary or "") >= FULL_MIN_CHARS for c in recent) >= FULL_RATIO * len(recent):
                r.warnings.append("요약 칸에 전문이 있음: 지금 수집기는 content 칸만 본문으로 써서 글 페이지를 다시 받음")
            for c in recent:
                r.items.append(self._page_item(r, c.title, c.url, c.published, c.summary))
            self._fail_rate(r)
        self._dup_feed(r)
        name = self._feed_title(res.text or "") or host_of(r.feed_url)
        r.suggested = {"id": _slug(host_of(r.feed_url)), "name": name, "kind": "primary", "feed": r.feed_url,
                       "fetch": fetch, "backfill": {"method": "rss_only"}}
        r.est_per_day_capped = r.est_per_day
        r.registrable = not r.reasons
        return None

    def _page_item(self, r: ProbeResult, title: str | None, url: str, published: datetime | None,
                   summary: str | None) -> ProbeItem:
        item = ProbeItem(title, url, _iso(published), body_from="page")
        res = self._get(url, "page", r)
        if res is None:
            item.error = "프로브 상한으로 확인 안 함"
            item.body_from = None
            return item
        if not res.ok or not res.text:
            item.error = res.error or "본문 없음"
            return item
        if not (res.content_type or "").startswith(("text/html", "application/xhtml")):
            item.error = f"허용 밖 형식: {res.content_type}"
            return item
        text = trafilatura.extract(res.text, url=res.final_url, include_comments=False, favor_recall=True) or ""
        item.body_chars, item.has_body = len(text), len(text) >= MIN_BODY
        item.keyword_pass = self._kw(title, summary, text)
        if not item.has_body:
            item.error = "본문 추출 실패" if not text else f"본문 짧음({len(text)}자)"
        return item

    def _fail_rate(self, r: ProbeResult) -> None:
        tried = [i for i in r.items if i.body_from == "page"]
        if not tried:
            return
        robots = sum(1 for i in tried if (i.error or "").startswith("robots"))
        fails = sum(1 for i in tried if not i.has_body)
        r.body_fail_rate = round(fails / len(tried), 2)
        if robots == len(tried):
            r.reject("글 페이지가 robots.txt로 막힘(본문을 얻을 수 없음)")
        elif r.body_fail_rate > MAX_FAIL_RATE:
            r.reject(f"본문 추출 실패율 {r.body_fail_rate:.0%}(상한 {MAX_FAIL_RATE:.0%}). 실패: "
                     + "; ".join(sorted({i.error or '' for i in tried if not i.has_body}))[:200])

    def _rates(self, r: ProbeResult, dates: list[datetime | None]) -> None:
        dated = sorted((d for d in dates if d), reverse=True)
        if not dated:
            r.warnings.append("항목에 날짜가 없어 하루 건수를 추정하지 못함")
            return
        cutoff = self.now - timedelta(days=30)
        r.recent_30d = sum(1 for d in dated if d >= cutoff)
        oldest = dated[-1]
        if oldest <= cutoff:
            r.est_per_day = round(r.recent_30d / 30, 2)
            r.per_day_basis = f"최근 30일 {r.recent_30d}건"
        else:
            span = max((self.now - oldest).total_seconds() / 86400, 1.0)
            r.est_per_day = round(len(dated) / span, 2)
            r.per_day_basis = f"피드가 최근 {span:.1f}일({len(dated)}건)만 담음: 이 기간 평균"
        if dated[0] < cutoff:
            r.warnings.append(f"최근 30일 새 글 없음(마지막 {dated[0].date()})")

    def _dup_feed(self, r: ProbeResult) -> None:
        host = host_of(r.feed_url or "")
        for s in self.sources.text:
            for u in (s.feed, s.backfill.url_template):
                if u and (u == r.feed_url or host_of(u) == host):
                    r.duplicate_of = s.id
                    r.reject(f"이미 있는 소스와 중복({s.id})")
                    return

    @staticmethod
    def _feed_title(text: str) -> str | None:
        import feedparser

        t = feedparser.parse(text).feed.get("title")
        return " ".join(t.split()) if t else None

    def _kw(self, title: str | None, summary: str | None = None, body: str | None = None) -> bool:
        return self.matcher.match(title, summary, body).filter_status == "pass"

    # ---------- arXiv ----------
    def _arxiv(self, url: str, r: ProbeResult) -> None:
        r.type = "arxiv"
        cats = _arxiv_categories(url)
        r.rule = "주소 패턴(arXiv)"
        if not cats:
            return r.reject("arXiv 주소에서 분류 코드를 찾지 못함(예: https://arxiv.org/list/cs.CL/new)") and None
        for h in arxiv_site.HOSTS:
            self.fetcher.set_interval(h, arxiv_site.INTERVAL_S)
        opt = config.ArxivOptions(categories=cats)
        r.feed_url = arxiv_site.feed_url(cats)
        res = self._get(r.feed_url, "feed", r)
        if res is None or not res.ok:
            return r.reject(f"arXiv RSS 실패: {res.error if res else '상한'}") and None
        rows = [x for x in arxiv_site.parse_rss(res.text or "") if x["announce_type"] in opt.announce_types]
        r.feed_entries = len(rows)
        if rows:
            r.per_day_basis = f"RSS 발표일 하루치(announce_type new) {len(rows)}건"
            r.est_per_day = round(len(rows) * 5 / 7, 1)  # 주 5일 발표
        else:
            r.warnings.append("RSS가 비어 있음(주말·휴일엔 발표 없음): 공식 API로 최근 7일 제출 건수를 셈")
            end = self.now - timedelta(days=2)  # 발표가 제출보다 늦다
            start = end - timedelta(days=7)
            q = " OR ".join(f"cat:{c}" for c in cats)
            span = f"submittedDate:[{start:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}]"
            api = (f"{arxiv_site.API}?search_query=({q.replace(' ', '+')})+AND+{span.replace(' ', '+')}"
                   f"&sortBy=submittedDate&sortOrder=descending&max_results=200")
            ares = self._get(api, "api", r)
            if ares is None or not ares.ok:
                return r.reject(f"arXiv API 실패: {ares.error if ares else '상한'}") and None
            total, rows = arxiv_site.parse_api(ares.text or "")
            if total is not None:
                r.est_per_day = round(total / 7, 1)
                r.per_day_basis = f"공식 API 최근 7일 제출 {total}건(교차 등록 포함)"
        if not rows:
            return r.reject("논문을 하나도 받지 못함") and None
        r.keyword_pass_rate = _ratio(self._kw(x["title"], x["abstract"]) for x in rows)
        r.language = "en"
        for x in rows[: self.max_items]:
            n = len(x["abstract"])
            r.items.append(ProbeItem(x["title"], x["url"], _iso(x["published"]), n, n >= MIN_BODY, "abstract",
                                     self._kw(x["title"], x["abstract"])))
        passing = (r.est_per_day or 0) * (r.keyword_pass_rate or 0)
        r.est_per_day_capped = round(min(opt.max_per_day * 5 / 7, passing or opt.max_per_day * 5 / 7), 1)
        r.suggested = {"id": "arxiv", "name": f"arXiv {', '.join(cats)}", "kind": "primary", "fetch": "arxiv",
                       "enabled": False, "arxiv": {"categories": cats, "max_per_day": opt.max_per_day}}
        r.warnings.append("본문은 초록뿐(PDF 안 받음). 하루 상한은 키워드 점수 상위로 자름")
        r.registrable = not r.reasons
        return None

    # ---------- Hacker News ----------
    def _hackernews(self, r: ProbeResult) -> None:
        r.type, r.rule = "hackernews", "주소 패턴(Hacker News)"
        opt = config.HackerNewsOptions()
        end = datetime(self.now.year, self.now.month, self.now.day, tzinfo=KST)
        start = end - timedelta(days=7)
        res = self._get(hn_site.search_url(start, end, opt.min_points), "api", r)
        if res is None or not res.ok:
            return r.reject(f"HN 검색 API 실패: {res.error if res else '상한'}") and None
        data = json.loads(res.text or "{}")
        rows = hn_site.parse_hits(data)
        total = int(data.get("nbHits") or len(rows))
        r.feed_url = hn_site.API
        r.feed_entries = total
        r.est_per_day = round(total / 7, 1)
        r.per_day_basis = f"최근 7일 점수 {opt.min_points} 이상 {total}건"
        r.language = "en"
        r.keyword_pass_rate = _ratio(self._kw(x["title"], None) for x in rows)
        rows.sort(key=lambda x: (not self._kw(x["title"]), -x["points"]))
        for x in rows[: self.max_items]:
            if x["origin_url"]:
                it = self._page_item(r, x["title"], x["origin_url"], x["published"], None)
                it.url = x["url"]
            else:
                t = _text(x["story_text"] or "")
                it = ProbeItem(x["title"], x["url"], _iso(x["published"]), len(t), len(t) >= MIN_BODY, "self_text",
                               self._kw(x["title"], None, t))
            r.items.append(it)
        self._fail_rate(r)
        if r.reasons and r.body_fail_rate is not None:  # 원문이 여러 사이트라 실패율은 경고로만
            r.warnings += [f"원문 본문 추출 실패율 {r.body_fail_rate:.0%}(원문 사이트가 제각각)"]
            r.reasons = [x for x in r.reasons if not x.startswith("본문 추출 실패율")]
        passing = (r.est_per_day or 0) * (r.keyword_pass_rate or 0)
        r.est_per_day_capped = round(min(opt.max_per_day, max(passing, 0.0)), 1)
        r.suggested = {"id": "hackernews", "name": "Hacker News", "kind": "curation", "fetch": "hackernews",
                       "enabled": False, "hackernews": {"min_points": opt.min_points, "max_per_day": opt.max_per_day}}
        r.warnings.append("하루 상한은 키워드 통과 글 우선·점수 순. GeekNews와 원문이 겹치면 URL 중복 연결로 합쳐짐")
        r.registrable = not r.reasons
        return None

    # ---------- GitHub 릴리스 ----------
    def _github_releases(self, repo: str, r: ProbeResult) -> None:
        r.type, r.rule = "github_releases", "주소 패턴 github.com/<owner>/<repo>"
        r.feed_url = f"https://github.com/{repo}/releases.atom"
        if any(t.repo.lower() == repo.lower() for t in self.sources.github.tracked):
            r.duplicate_of = "github_releases"
            r.reject(f"이미 추적 중인 레포({repo})")
        res = self._get(r.feed_url, "feed", r)
        if res is None or not res.ok:
            return r.reject(f"릴리스 피드 실패: {res.error if res else '상한'}") and None
        entries = parse_feed(res.text or "")
        r.feed_entries = len(entries)
        self._rates(r, [c.published for c in entries])
        r.est_per_day_capped = r.est_per_day
        r.language = "en"
        for c in entries[: self.max_items]:
            t = _text(c.content_html or "")
            r.items.append(ProbeItem(c.title, c.url, _iso(c.published), len(t), bool(t), "feed",
                                     self._kw(f"{repo} {c.title or ''}", t)))
        if not entries:
            r.reject("릴리스가 없음(태그만 쓰는 레포일 수 있음)")
        r.suggested = {"github.tracked": [{"repo": repo}]}
        r.registrable = not r.reasons
        return None

    # ---------- 유튜브 ----------
    def _youtube(self, channel_id: str, r: ProbeResult, *, rule: str) -> None:
        r.type, r.rule = "youtube_channel", rule
        r.feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
        if any(v.channel_id == channel_id for v in self.sources.video):
            r.duplicate_of = next(v.id for v in self.sources.video if v.channel_id == channel_id)
            r.reject(f"이미 있는 채널({r.duplicate_of})")
        res = self._get(r.feed_url, "feed", r)
        if res is None or not res.ok:
            return r.reject(f"채널 RSS 실패: {res.error if res else '상한'}") and None
        vids = parse_channel_rss(res.text or "")
        r.feed_entries = len(vids)
        self._rates(r, [v["published"] for v in vids])
        r.est_per_day_capped = r.est_per_day
        r.language = _lang(" ".join(v["title"] or "" for v in vids))
        for v in vids[: self.max_items]:
            r.items.append(ProbeItem(v["title"], f"https://www.youtube.com/watch?v={v['video_id']}",
                                     _iso(v["published"]), len(v["description"]), False, "none",
                                     self._kw(v["title"], v["description"])))
        r.warnings.append("본문 없음: 전사는 video 단계(로컬 Whisper). 영상 처리 시간 예산(90분/일)에 영향")
        r.suggested = {"video": {"id": _slug(channel_id), "name": "", "channel_id": channel_id, "feed": r.feed_url}}
        r.registrable = not r.reasons
        return None


# ---------- 도우미 ----------
def _arxiv_categories(url: str) -> list[str]:
    parts = urlsplit(url)
    seg = [s for s in parts.path.split("/") if s]
    if seg and seg[0] in ("list", "archive", "rss", "atom") and len(seg) >= 2:
        return [c for c in seg[1].split("+") if re.match(r"^[a-z-]+(\.[A-Za-z-]+)?$", c)]
    q = parse_qs(parts.query).get("search_query", [""])[0]
    return re.findall(r"cat:([a-z-]+\.[A-Za-z-]+)", q)


def _text(html: str) -> str:
    from .text import _html_text

    return _html_text(html) if html else ""


def _iso(d: datetime | None) -> str | None:
    return d.astimezone(KST).isoformat(timespec="minutes") if d else None


def _ratio(flags: Any) -> float | None:
    vals = list(flags)
    return round(sum(vals) / len(vals), 2) if vals else None


def _lang(text: str) -> str:
    hangul = sum(1 for ch in text if "가" <= ch <= "힣")
    letters = sum(1 for ch in text if ch.isalpha())
    return "ko" if letters and hangul / letters > 0.3 else "en"


def _slug(text: str) -> str:
    base = re.sub(r"^(www|blog|news)\.", "", text.lower())
    return re.sub(r"[^a-z0-9]+", "_", base.split(".")[0] if "." in base else base).strip("_") or "source"


def probe(url: str, **kw: Any) -> ProbeResult:
    p = Prober(**kw)
    try:
        return p.probe(url)
    finally:
        if "fetcher" not in kw:
            p.fetcher.close()


def render(r: ProbeResult) -> str:
    lines = [f"주소: {r.input_url}", f"유형: {r.type or '-'} ({r.rule or '판별 못 함'})",
             f"등록 가능: {'예' if r.registrable else '아니오'}"]
    lines += [f"  이유: {x}" for x in r.reasons]
    lines += [f"  주의: {x}" for x in r.warnings]
    if r.feed_url:
        lines.append(f"피드: {r.feed_url} (항목 {r.feed_entries})")
    lines.append(f"언어: {r.language or '-'} / 하루 예상: {r.est_per_day if r.est_per_day is not None else '-'}"
                 f"({r.per_day_basis or '-'}) / 상한 적용 뒤: {r.est_per_day_capped if r.est_per_day_capped is not None else '-'}")
    lines.append(f"키워드 통과 비율: {r.keyword_pass_rate if r.keyword_pass_rate is not None else '-'} / "
                 f"본문 실패율: {r.body_fail_rate if r.body_fail_rate is not None else '-'}")
    for i in r.items:
        lines.append(f"  - {i.published or '날짜 없음'} | {'본문' if i.has_body else '본문 없음'} {i.body_chars}자"
                     f"({i.body_from}) | {'키워드 통과' if i.keyword_pass else '키워드 없음'} | {(i.title or '')[:70]}"
                     + (f" | {i.error}" if i.error else ""))
    if r.suggested:
        lines.append("설정 예: " + json.dumps(r.suggested, ensure_ascii=False))
    lines.append(f"요청 {r.requests}회, {r.elapsed_s}초")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m trendsit.collect.probe", description="소스 주소 시험 수집(DB 쓰기 없음)")
    ap.add_argument("url", nargs="+")
    ap.add_argument("--json", action="store_true", help="결과를 JSON으로")
    ap.add_argument("--items", type=int, default=5, help="시험 수집 항목 수(최대 5)")
    ap.add_argument("--config-dir", type=Path, default=None)
    args = ap.parse_args(argv)
    src = config.load("sources.yaml", args.config_dir)
    kw = config.load("keywords.yaml", args.config_dir)
    fetcher = Fetcher(None, use_cache=False)
    out = []
    try:
        for u in args.url:
            r = Prober(fetcher, sources=src, keywords=kw, max_items=max(1, min(args.items, 5))).probe(u)
            out.append(r)
            if not args.json:
                print(render(r) + "\n")
    finally:
        fetcher.close()
    if args.json:
        print(json.dumps([asdict(r) for r in out], ensure_ascii=False, indent=1))
    return 0 if all(r.registrable for r in out) else 2


if __name__ == "__main__":
    sys.exit(main())
