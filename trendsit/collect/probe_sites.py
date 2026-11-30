"""소스 프로브의 결과 모양(ProbeItem·ProbeResult), 주소 패턴 유형별 프로브(arXiv·Hacker News·GitHub 릴리스·유튜브), 도우미.

probe.py에서 나눠 옮겼다. Prober가 SiteProbes를 상속하고, probe.py가 이 이름들을 다시 내보낸다.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ..core import config
from .sites import arxiv as arxiv_site
from .sites import hackernews as hn_site
from .sites.common import KST
from .text import MIN_BODY, parse_feed
from .youtube import parse_channel_rss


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



class SiteProbes:
    """주소 패턴으로 정해지는 유형의 프로브. Prober의 _get·_kw·_page_item·_fail_rate·_rates와 속성을 쓴다."""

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

