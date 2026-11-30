"""글 수집: RSS → (부족하면 백필) → 기간 필터 → 본문 추출 → 링크 판별 → 키워드 매칭 → 칠판 저장."""

from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import feedparser
import trafilatura

from ..core.config import KeywordsConfig, LinkKindsConfig, TextSource
from ..core.db import DB
from .fetch import Fetcher, FetchResult
from .keywords import KeywordMatcher
from .links import classify, extract_links, host_of, url_id
from .sites import aitimes, anthropic, arxiv, geeknews, hackernews, simonw
from .sites.common import KST, block_text, doc

VIDEO_HOSTS = ("youtube.com", "m.youtube.com", "youtu.be", "vimeo.com")  # 원문이 영상이면 본문을 받지 않음(S4 몫)
MIN_BODY = 300  # 이보다 짧으면 body_status=short
TEXT_TTL = timedelta(weeks=8)  # 본문 보관 기간(저작권). 이후 본문만 지움
MONTHS = [calendar.month_abbr[i] for i in range(13)]  # Jan, Feb, ...


class SourceFailed(Exception):
    """소스 전체를 가져오지 못함(피드 실패 등). 다른 소스는 계속한다."""


@dataclass
class Candidate:
    url: str
    title: str | None = None
    published: datetime | None = None
    published_estimated: bool = False
    summary: str | None = None
    content_html: str | None = None  # feed_full 본문
    via: str = "rss"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class SourceStats:
    source_id: str
    n_in_range: int = 0  # 기간 안 후보(개발용 상한 적용 전)
    n_seen: int = 0  # 이번에 처리한 후보
    n_new: int = 0
    n_backfilled: int = 0  # 새 항목 중 백필로 얻은 것
    n_skipped: int = 0  # 이미 있음
    n_out_of_range: int = 0  # 글 페이지에서 얻은 게시 시각이 기간 밖이라 저장하지 않음
    n_self_excluded: int = 0  # 원문 링크가 소스 자신인 글(GeekNews Show GN 등). 수집에서 빼고 건수만
    backfill_pages: int = 0
    rss_oldest: str | None = None
    covered: bool = True
    body: dict[str, int] = field(default_factory=dict)  # body_status별 건수
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    fetch_errors: dict[str, int] = field(default_factory=dict)  # 본문 가져오기 실패 이유별 건수
    skip_reasons: dict[str, int] = field(default_factory=dict)  # 의도적으로 건너뛴 이유별 건수(robots, 형식, 영상)
    n_undated: int = 0  # 게시 시각이 없어 기간을 판단할 수 없는 목록 행(list_origin)
    pages_per_day: int | None = None  # 날짜별 목록에서 날짜당 읽은 페이지 수 상한(설정값)

    def summary_text(self) -> str:
        parts = [f"{self.source_id}: 신규 {self.n_new}건"]
        if self.backfill_pages:
            parts.append(f"백필 {self.backfill_pages}페이지({self.n_backfilled}건)")
        bad = self.body.get("failed", 0) + self.body.get("short", 0)
        if bad:
            parts.append(f"본문 실패·짧음 {bad}건")
        if self.fetch_errors:
            top = sorted(self.fetch_errors.items(), key=lambda kv: -kv[1])[:2]
            parts.append("실패 이유 " + ", ".join(f"{k} {v}건" for k, v in top))
        if self.skip_reasons:
            parts.append(f"의도적 건너뜀 {sum(self.skip_reasons.values())}건")
        if self.n_skipped:
            parts.append(f"기존 {self.n_skipped}건 건너뜀")
        if self.n_self_excluded:
            parts.append(f"자기 글 {self.n_self_excluded}건 제외")
        if self.n_out_of_range:
            parts.append(f"기간 밖 {self.n_out_of_range}건 제외")
        if not self.covered:
            parts.append("기간 부족")
        if self.errors:
            parts.append(f"오류 {len(self.errors)}건")
        return ", ".join(parts)


def to_kst(dt: datetime | None) -> datetime | None:
    return dt.astimezone(KST) if dt else None


def iso_week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _struct_dt(t: Any) -> datetime | None:
    return datetime(*t[:6], tzinfo=UTC) if t else None


def parse_feed(text: str) -> list[Candidate]:
    feed = feedparser.parse(text)
    if feed.bozo and not feed.entries:
        raise SourceFailed(f"피드 해석 실패: {feed.get('bozo_exception')}")
    out = []
    for e in feed.entries:
        link = e.get("link")
        if not link:
            continue
        published = _struct_dt(e.get("published_parsed") or e.get("updated_parsed"))
        content = (e.get("content") or [{}])[0].get("value")
        out.append(Candidate(url=link, title=e.get("title"), published=published, published_estimated=published is None,
                             summary=_html_text(e.get("summary") or ""), content_html=content))
    return out


def _html_text(fragment: str) -> str:
    if not fragment or "<" not in fragment:
        return fragment
    try:
        return block_text(doc(f"<div>{fragment}</div>"))
    except Exception:  # noqa: BLE001 - 깨진 조각은 원문 그대로
        return fragment


def _render(template: str, *, page: int | None = None, day: date | None = None, since: date | None = None,
            until: date | None = None) -> str:
    values: dict[str, Any] = {}
    if page is not None:
        values["page"] = page
    if day is not None:
        values.update(date=day.isoformat(), yyyy=day.year, Mon=MONTHS[day.month], d=day.day)
    if since is not None:
        values["since"] = since.isoformat()
    if until is not None:
        values["until"] = until.isoformat()
    return template.format(**values)


class TextCollector:
    def __init__(self, db: DB, fetcher: Fetcher, keywords: KeywordsConfig, link_kinds: LinkKindsConfig, *,
                 run_id: str, no_body: bool = False, max_items: int | None = None, today: date | None = None):
        self.db, self.fetcher = db, fetcher
        self.matcher = KeywordMatcher(keywords)
        self.link_kinds = link_kinds
        self.run_id = run_id
        self.no_body = no_body
        self.max_items = max_items  # 개발용 작은 샘플
        self._last_error: str | None = None
        self.today = today or datetime.now(KST).date()  # 평소 목록과 날짜별 목록을 가르는 기준(테스트에서 고정)
        self._range: tuple[date, date] = (date.min, date.max)
        self._src: TextSource | None = None

    # ---------- 소스 하나 ----------
    def collect(self, src: TextSource, since: date, until: date) -> SourceStats:
        st = SourceStats(src.id)
        self._range, self._src = (since, until), src
        if src.request_interval_s:  # 이 소스 도메인은 천천히
            for u in (src.feed, src.backfill.url_template):
                if u:
                    self.fetcher.set_interval(urlsplit(u).hostname or "", src.request_interval_s)
        if src.fetch == "list_origin":
            return self._collect_lists(src, since, until, st)
        if src.fetch == "arxiv":
            return self._collect_arxiv(src, since, until, st)
        if src.fetch == "hackernews":
            return self._collect_hn(src, since, until, st)
        res = self.fetcher.fetch(src.feed or "", kind="feed")
        if not res.ok:
            raise SourceFailed(f"피드 실패: {res.error}")
        entries = parse_feed(res.text or "")
        dated = [to_kst(c.published) for c in entries if c.published]
        oldest = min(dated).date() if dated else None
        st.rss_oldest = oldest.isoformat() if oldest else None

        backfilled: list[Candidate] = []
        # RSS의 가장 오래된 날은 그날을 일부만 담을 수 있으므로, 시작일이 그날과 같아도 백필한다
        if oldest is None or since <= oldest:
            if src.backfill.method == "rss_only":
                st.covered = False
                st.notes.append(f"RSS 가장 오래된 항목 {oldest}, 요청 시작 {since}: 백필 방법 없음(rss_only)")
            else:
                backfilled = self._backfill(src, since, until, oldest, st)

        merged: dict[str, Candidate] = {}
        for c in [*entries, *backfilled]:  # RSS 항목이 먼저(피드 요약, 본문 보존). 백필에만 있는 정보는 합친다
            kept = merged.setdefault(url_id(c.url), c)
            if kept is not c:
                kept.extra = c.extra | kept.extra
                kept.published = kept.published or c.published
                kept.summary = kept.summary or c.summary
        in_range = [c for c in merged.values() if c.published is None or since <= to_kst(c.published).date() <= until]
        st.n_in_range = len(in_range)
        if self.max_items:
            in_range = in_range[: self.max_items]
        for c in in_range:
            self._save(src, c, st)
        return st

    # ---------- 목록 수집(list_origin, GeekNews) ----------
    def _collect_lists(self, src: TextSource, since: date, until: date, st: SourceStats) -> SourceStats:
        """RSS, 상세 페이지, 메인 화면 없이 날짜별 목록만(S1 Q1, Q5). 매일 수집(어제)과 백필이 같은 방식이고,
        날짜당 backfill.pages_per_day페이지. 오늘은 하루가 끝나지 않아 읽지 않는다. 같은 글은 topic id로 한 번.
        원문 링크가 자기 자신인 글은 빼고 센다."""
        last = min(until, self.today - timedelta(days=1))
        if until > last:
            st.notes.append(f"오늘({self.today})은 하루가 끝나지 않아 날짜별 목록을 읽지 않음")
        rows: list[Candidate] = []
        day = since
        while day <= last:
            rows += self._archive_day(src, day, st)
            day += timedelta(days=1)
        merged: dict[str, Candidate] = {}
        for c in rows:
            merged.setdefault(c.extra["external_id"], c)
        st.n_undated = sum(1 for c in merged.values() if not c.published)
        if st.n_undated:
            st.notes.append(f"게시 시각이 없어 기간을 판단할 수 없는 목록 행 {st.n_undated}건(수집 안 함)")
        in_range = [c for c in merged.values() if c.published and since <= to_kst(c.published).date() <= until]
        st.n_self_excluded = sum(1 for c in in_range if not c.extra.get("origin_url"))
        in_range = [c for c in in_range if c.extra.get("origin_url")]
        st.n_in_range = len(in_range)
        if self.max_items:
            in_range = in_range[: self.max_items]
        for c in in_range:
            self._save(src, c, st)
        return st

    # ---------- 분류·점수로 양을 제한하는 유형(arxiv, hackernews) ----------
    def _existing_on(self, src: TextSource, day: date) -> int:
        return self.db.conn.execute("SELECT COUNT(*) FROM items WHERE source_id=? AND day=?",
                                    (src.id, day.isoformat())).fetchone()[0]

    def _save_capped(self, src: TextSource, cands: list[Candidate], cap: int, st: SourceStats,
                     key: Any) -> None:
        """게시일(한국 시간)마다 key 순으로 정렬해 하루 cap건까지. 같은 날 이미 저장한 건수도 cap에 센다."""
        since, until = self._range
        by_day: dict[date, list[Candidate]] = {}
        for c in cands:
            d = to_kst(c.published).date() if c.published else None
            if d is None or not since <= d <= until:
                continue
            by_day.setdefault(d, []).append(c)
        st.n_in_range = sum(len(v) for v in by_day.values())
        capped = 0
        for d in sorted(by_day):
            rows = sorted(by_day[d], key=key)
            fresh = [c for c in rows if self.db.item_by_external(src.id, c.extra["external_id"]) is None]
            room = max(cap - self._existing_on(src, d), 0)
            capped += max(len(fresh) - room, 0)
            st.n_skipped += len(rows) - len(fresh)
            for c in fresh[:room][: self.max_items or None]:
                self._save(src, c, st)
        if capped:
            st.notes.append(f"하루 최대 {cap}건 상한으로 {capped}건 저장 안 함")

    def _collect_arxiv(self, src: TextSource, since: date, until: date, st: SourceStats) -> SourceStats:
        """공식 RSS 하루치(발표일 = 게시일). 백필 없음: RSS는 최근 발표일 하나만 담는다."""
        opt = src.arxiv
        assert opt is not None
        for h in arxiv.HOSTS:
            self.fetcher.set_interval(h, max(arxiv.INTERVAL_S, src.request_interval_s or 0))
        res = self.fetcher.fetch(arxiv.feed_url(opt.categories), kind="feed")
        if not res.ok:
            raise SourceFailed(f"arXiv RSS 실패: {res.error}")
        rows = [r for r in arxiv.parse_rss(res.text or "") if r["announce_type"] in opt.announce_types]
        dated = [to_kst(r["published"]).date() for r in rows if r["published"]]
        st.rss_oldest = min(dated).isoformat() if dated else None
        if not dated:
            st.notes.append("arXiv RSS가 비어 있음(주말·휴일엔 발표 없음)")
        elif since < min(dated):
            st.covered = False
            st.notes.append(f"arXiv RSS는 최근 발표일({min(dated)})만 담음: {since}부터는 백필 없음")
        cands = []
        for r in rows:
            m = self.matcher.match(r["title"], r["abstract"])
            cands.append(Candidate(url=r["url"], title=r["title"], published=r["published"], via="rss",
                                   extra={"external_id": f"arxiv:{r['arxiv_id']}", "abstract": r["abstract"],
                                          "rank": (m.filter_status != "pass", -m.score),
                                          "meta": {"arxiv_id": r["arxiv_id"], "categories": r["categories"],
                                                   "announce_type": r["announce_type"], "authors": r["authors"]}}))
        self._save_capped(src, cands, opt.max_per_day, st, key=lambda c: c.extra["rank"])
        return st

    def _collect_hn(self, src: TextSource, since: date, until: date, st: SourceStats) -> SourceStats:
        """검색 API로 기간·점수 문턱을 한 번에. 게시일마다 키워드 통과 우선, 점수 높은 순으로 하루 상한까지."""
        opt = src.hackernews
        assert opt is not None
        start = datetime(since.year, since.month, since.day, tzinfo=KST)
        end = datetime(until.year, until.month, until.day, tzinfo=KST) + timedelta(days=1)
        rows: list[dict[str, Any]] = []
        for page in range(hackernews.MAX_PAGES):
            res = self.fetcher.fetch(hackernews.search_url(start, end, opt.min_points, page), kind="api")
            st.backfill_pages += 1
            if not res.ok:
                if page == 0:
                    raise SourceFailed(f"HN 검색 API 실패: {res.error}")
                st.errors.append(f"HN 검색 {page}페이지: {res.error}")
                st.covered = False
                break
            try:
                data = json.loads(res.text or "")
            except ValueError as e:
                raise SourceFailed(f"HN 검색 API 응답 해석 실패: {e}") from e
            rows += hackernews.parse_hits(data)
            if page + 1 >= int(data.get("nbPages") or 0):
                break
        cands = []
        for r in rows:
            if not r["origin_url"] and not opt.include_self_posts:
                st.n_self_excluded += 1
                continue
            m = self.matcher.match(r["title"])
            cands.append(Candidate(url=r["url"], title=r["title"], published=r["published"], via="rss",
                                   extra={"external_id": f"hn:{r['hn_id']}", "origin_url": r["origin_url"],
                                          "story_text": r["story_text"],
                                          "rank": (m.filter_status != "pass", -r["points"]),
                                          "meta": {"hn_id": r["hn_id"], "points": r["points"],
                                                   "comments": r["comments"]}}))
        self._save_capped(src, cands, opt.max_per_day, st, key=lambda c: c.extra["rank"])
        return st

    # ---------- 백필 ----------
    def _backfill(self, src: TextSource, since: date, until: date, oldest: date | None,
                  st: SourceStats) -> list[Candidate]:
        bf = src.backfill
        out: list[Candidate] = []
        if bf.method == "day_archive":
            last = min(until, oldest) if oldest else until  # RSS가 덮는 날은 건너뛰되, 가장 오래된 날은 다시 본다
            # 아카이브가 UTC 날짜면 한국 시간 시작일 0~9시 글이 전날 아카이브에 있다
            day = since - timedelta(days=1) if bf.archive_tz == "utc" else since
            while day <= last:
                out += self._archive_day(src, day, st)
                day += timedelta(days=1)
        elif bf.method == "list_pages":
            out += self._list_pages(src, since, until, st)
        for c in out:
            c.via = "backfill"
        return out

    def _archive_day(self, src: TextSource, day: date, st: SourceStats) -> list[Candidate]:
        template = src.backfill.url_template or ""
        per_day = src.backfill.pages_per_day  # 날짜당 페이지 수(예: GeekNews 1 = 그날 점수 상위 약 20건)
        st.pages_per_day = per_day
        pages = range(1, (per_day or src.backfill.max_pages) + 1) if "{page}" in template else [None]
        out: list[Candidate] = []
        for page in pages:
            url = _render(template, page=page, day=day)
            res = self.fetcher.fetch(url, kind="page")
            st.backfill_pages += 1
            if not res.ok:
                if res.status == 404 and page in (None, 1):  # 그날 글이 없는 아카이브
                    st.notes.append(f"아카이브 없음(404): {day}")
                    break
                if res.status == 404:  # 페이지 끝
                    break
                st.errors.append(f"백필 {url}: {res.error}")
                st.covered = False
                break
            rows = self._parse_archive(src, res.text or "", day)
            out += rows
            if not rows and page in (None, 1) and src.fetch == "list_origin":
                # GeekNews는 매일 글이 있다. 1페이지 0행은 구조 변경이나 확인 화면 의심
                st.errors.append(f"백필 {url}: 200인데 0행(구조 변경이나 확인 화면 의심)")
                st.covered = False
                break
            if not rows or page is None or len(rows) < 20:  # 빈 페이지나 마지막 페이지
                break
        else:
            if pages and len(pages) > 1 and per_day is None:  # 페이지 상한까지 읽고도 끝나지 않음
                st.covered = False
                st.notes.append(f"아카이브 {day}가 페이지 상한 {src.backfill.max_pages}에 닿음")
        return out

    def _parse_archive(self, src: TextSource, text: str, day: date) -> list[Candidate]:
        if src.id == "geeknews":
            return [Candidate(url=r["url"], title=r["title"], published=r["published"], summary=r["desc"],
                              via="backfill",
                              extra={"origin_url": r["origin_url"], "external_id": f"topic:{r['topic_id']}",
                                     "meta": {"topic_id": r["topic_id"], "points": r["points"],
                                              "comments": r["comments"]}})
                    for r in geeknews.parse_list(text)]
        if src.id == "simonw":
            return [Candidate(url=r["url"], title=r["title"], published=r["published"] or
                              datetime(day.year, day.month, day.day, tzinfo=UTC),
                              published_estimated=r["published_estimated"], content_html=r["content_html"])
                    for r in simonw.parse_day(text, day)]
        raise SourceFailed(f"{src.id}: day_archive 파서 없음")

    def _list_pages(self, src: TextSource, since: date, until: date, st: SourceStats) -> list[Candidate]:
        bf = src.backfill
        out: list[Candidate] = []
        first_url = _render(bf.url_template or "", page=1, since=since, until=until)
        reached = False  # --since보다 앞선 항목까지 닿았거나, 목록 끝(빈 페이지)까지 읽음
        for page in range(1, bf.max_pages + 1):
            template = bf.url_template if page == 1 or not bf.page_template else bf.page_template
            if page > 1 and "{page}" not in (template or ""):
                break  # 페이지 넘김이 없는 목록
            url = _render(template or "", page=page, since=since, until=until)
            # 2페이지부터(더보기 AJAX 등)는 브라우저처럼 1페이지를 Referer로 보낸다
            headers = {"Referer": first_url, "X-Requested-With": "XMLHttpRequest"} if page > 1 else None
            rows = None
            for attempt in range(2):  # 목록 응답 해석 실패(일시적 거부 등)는 3초 뒤 한 번 더
                res = self.fetcher.fetch(url, kind="page", headers=headers)
                st.backfill_pages += 1
                if not res.ok:
                    st.errors.append(f"백필 {url}: {res.error}")
                    break
                try:
                    rows = self._parse_list(src, res.text or "", page, since, until)
                    break
                except ValueError as e:
                    if attempt == 1:
                        st.errors.append(f"백필 {url}: {e}")
                    else:
                        self.fetcher.sleep(3.0)
            if rows is None:  # 이 백필만 멈추고 기록
                break
            out += rows
            dated = [to_kst(c.published).date() for c in rows if c.published]
            # 기간으로 거른 목록({since}가 있는 주소)에는 기간 안에 수정된 예전 글이 섞여 날짜 순이 아니다 → 빈 페이지까지
            date_filtered = "{since}" in (bf.url_template or "")
            if not rows or (not date_filtered and dated and min(dated) < since):
                reached = True
                break
        if not reached:
            st.covered = False
            st.notes.append(f"목록 백필이 {since}까지 닿지 못함(페이지 {st.backfill_pages}, 상한 {bf.max_pages} 또는 오류)")
        return out

    def _parse_list(self, src: TextSource, text: str, page: int, since: date, until: date) -> list[Candidate]:
        if src.id == "aitimes":
            rows = aitimes.parse_list_html(text, since, until) if page == 1 else aitimes.parse_ajax(text)
        elif src.id == "anthropic":
            rows = anthropic.parse_list(text)
        else:
            raise SourceFailed(f"{src.id}: list_pages 파서 없음")
        return [Candidate(url=r["url"], title=r["title"], published=r["published"],
                          published_estimated=r.get("published_estimated", False)) for r in rows]

    # ---------- 항목 하나 ----------
    def _save(self, src: TextSource, c: Candidate, st: SourceStats) -> None:
        ext = c.extra.get("external_id") or url_id(c.url)
        existing = self.db.item_by_external(src.id, ext)
        # 이미 있으면 건너뛴다. 본문이 비었던 항목(failed, 또는 --no-body로 건너뛴 항목)만 다시 시도
        retry = existing is not None and (existing["body_status"] == "failed" or (
            existing["body_status"] == "skipped" and not self.no_body))
        if existing is not None and not retry:
            st.n_skipped += 1
            return
        st.n_seen += 1
        self._last_error = None
        body, status, links, origin_summary, published = self._body(src, c)
        if status == "failed":
            reason = (self._last_error or "본문 추출 실패")[:80]
            st.fetch_errors[reason] = st.fetch_errors.get(reason, 0) + 1
        elif status.startswith("skip_"):
            reason = (self._last_error or status)[:80]
            st.skip_reasons[reason] = st.skip_reasons.get(reason, 0) + 1
        if c.published is None and published is not None:
            c.published = published
            c.published_estimated = published.hour == 0 and published.minute == 0  # 메타데이터가 날짜만 줌
        when = to_kst(c.published) or datetime.now(KST)
        estimated = c.published is None or c.published_estimated
        since, until = self._range
        if not since <= when.date() <= until:  # 글 페이지에서 얻은 날짜(또는 수집 시각)가 기간 밖
            st.n_out_of_range += 1
            return
        m = self.matcher.match(c.title, c.summary, body)
        item = {
            "source_id": src.id, "channel": "text", "kind": src.kind, "external_id": ext, "url": c.url,
            "title": c.title, "published_at": when.isoformat(timespec="seconds"), "published_estimated": estimated,
            "day": when.date().isoformat(), "week": iso_week(when.date()), "summary_feed": c.summary,
            "body_status": status, "filter_status": m.filter_status, "filter_reason": m.filter_reason,
            "score": m.score, "run_id": self.run_id, "via": c.via, "meta_json": c.extra.get("meta"),
        }
        for x in links:
            x["kind"] = classify(x["url"], self.link_kinds)
        self.db.save_item(item, text=body, origin_summary=origin_summary,
                          expires_at=(datetime.now(KST) + TEXT_TTL).isoformat(timespec="seconds") if body else None,
                          links=links, keywords=m.keywords, replace_id=existing["id"] if existing else None)
        if existing is None:
            st.n_new += 1
            st.n_backfilled += int(c.via == "backfill")
        st.body[status] = st.body.get(status, 0) + 1

    def _body(self, src: TextSource, c: Candidate
              ) -> tuple[str | None, str, list[dict[str, Any]], str | None, datetime | None]:
        """(본문, body_status, 링크, 소스 요약, 페이지에서 찾은 게시 시각)."""
        if src.fetch == "arxiv":  # 본문은 초록(피드에 있음). PDF는 받지 않는다
            text = c.extra.get("abstract") or ""
            return text or None, ("ok" if len(text) >= MIN_BODY else "short" if text else "failed"), [], None, None
        if src.fetch == "hackernews" and not c.extra.get("origin_url"):  # Ask HN 등 자기 글: HN 본문
            text = _html_text(c.extra.get("story_text") or "")
            return text or None, ("ok" if len(text) >= MIN_BODY else "short" if text else "failed"), [], None, None
        if src.fetch in ("list_origin", "hackernews") and self.no_body:  # 원문 링크는 목록에서 얻으므로 본문을 건너뛰어도 저장
            return None, "skipped", [{"url": c.extra["origin_url"], "anchor": c.title or "", "role": "origin_candidate"}], \
                c.summary, None
        if self.no_body:
            return None, "skipped", [], None, None
        if src.fetch == "feed_full" and c.content_html:
            text = _html_text(c.content_html)
            links = [x | {"role": "body"} for x in extract_links(c.content_html, c.url)]
            return text, ("ok" if len(text) >= MIN_BODY else "short"), links, None, None
        if src.fetch in ("list_origin", "hackernews"):  # 본문은 원문 링크에서. 목록의 요약 앞부분은 소스 요약으로
            origin = c.extra["origin_url"]
            head = [{"url": origin, "anchor": c.title or "", "role": "origin_candidate"}]
            text, status, links, _, _ = self._fetch_page(origin)
            return text, status, head + [x for x in links if x["url"] != origin], c.summary, None
        return self._fetch_page(c.url)

    def _fetch_page(self, url: str
                    ) -> tuple[str | None, str, list[dict[str, Any]], str | None, datetime | None]:
        """글 페이지 하나. 의도적으로 건너뛴 것(robots, 허용 밖 형식, 영상)은 skip_*로 따로 센다(실패와 구별)."""
        if host_of(url) in VIDEO_HOSTS:
            self._last_error = "영상 링크"
            return None, "skip_video", [], None, None
        res: FetchResult = self.fetcher.fetch(url, kind="page")
        if not res.ok or not res.text:
            self._last_error = res.error or "본문 없음"
            err = res.error or ""
            if err.startswith("robots.txt가 막음"):  # robots.txt를 못 읽은 경우(타임아웃, 5xx)는 실패로 센다
                return None, "skip_robots", [], None, None
            if err.startswith("허용 밖 형식"):
                return None, "skip_type", [], None, None
            return None, "failed", [], None, None
        return self._extract(res)

    def _extract(self, res: FetchResult
                 ) -> tuple[str | None, str, list[dict[str, Any]], str | None, datetime | None]:
        xml = trafilatura.extract(res.text, url=res.final_url, output_format="xml", include_links=True,
                                  include_comments=False, favor_recall=True)
        text = trafilatura.extract(res.text, url=res.final_url, include_comments=False, favor_recall=True) or ""
        meta = trafilatura.extract_metadata(res.text)
        published = None
        if meta is not None and meta.date:
            try:
                published = datetime.fromisoformat(meta.date).replace(tzinfo=KST)
            except ValueError:
                published = None
        links = [x | {"role": "body"} for x in extract_links(xml or "", res.final_url, xml_refs=True)]
        if not text:
            return None, "failed", links, None, published
        return text, ("ok" if len(text) >= MIN_BODY else "short"), links, None, published
