"""분류·점수로 양을 제한하는 유형(arxiv, hackernews)의 수집. text.py에서 나눠 옮겼고 TextCollector가 상속한다.

self.db·fetcher·matcher·max_items·_range·_save는 TextCollector가 준다. text.py의 이름은 함수 안에서 가져온다(순환 가져오기 피함).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..core.config import TextSource
from .sites import arxiv, hackernews
from .sites.common import KST

if TYPE_CHECKING:
    from .text import Candidate, SourceStats


class CappedSources:
    # ---------- 분류·점수로 양을 제한하는 유형(arxiv, hackernews) ----------
    def _existing_on(self, src: TextSource, day: date) -> int:
        return self.db.conn.execute("SELECT COUNT(*) FROM items WHERE source_id=? AND day=?",
                                    (src.id, day.isoformat())).fetchone()[0]

    def _save_capped(self, src: TextSource, cands: list[Candidate], cap: int, st: SourceStats,
                     key: Any) -> None:
        """게시일(한국 시간)마다 key 순으로 정렬해 하루 cap건까지. 같은 날 이미 저장한 건수도 cap에 센다."""
        from .text import to_kst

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
            # 저장하지 않은 글(본문 없는 HN 글 등)은 자리를 차지하지 않는다: 다음 순위로 채우되 시도는 자리의 2배까지
            saved = 0
            for c in fresh[: 2 * room][: self.max_items or None]:
                if saved >= room:
                    break
                saved += self._save(src, c, st)
        if capped:
            st.notes.append(f"하루 최대 {cap}건 상한으로 {capped}건 저장 안 함")

    def _collect_arxiv(self, src: TextSource, since: date, until: date, st: SourceStats) -> SourceStats:
        """공식 RSS 하루치(발표일 = 게시일). 백필 없음: RSS는 최근 발표일 하나만 담는다."""
        from .text import Candidate, SourceFailed, to_kst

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
        from .text import Candidate, SourceFailed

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
