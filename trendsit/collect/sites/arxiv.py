"""arXiv 분류별 새 논문: 공식 RSS(rss.arxiv.org). 이용 규칙(https://info.arxiv.org/help/api/tou.html, 2026-11-30 확인):
3초에 1번, 연결 하나. 피드는 하루 한 번(미 동부 자정) 갱신, 주말은 비어 있다. 분류는 +로 묶고 2,000건 상한
(https://info.arxiv.org/help/rss.html). 본문은 초록만 쓰고 PDF는 받지 않는다(e-print 저장·재배포 금지).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import feedparser

RSS = "https://rss.arxiv.org/rss/{cats}"
API = "https://export.arxiv.org/api/query"
HOSTS = ("rss.arxiv.org", "export.arxiv.org", "arxiv.org")
INTERVAL_S = 3.0  # 이용 규칙: 3초에 1번
_ANN = re.compile(r"Announce Type:\s*([a-z-]+)", re.I)
_ABS = re.compile(r"Abstract:\s*", re.I)
_ID = re.compile(r"(\d{4}\.\d{4,6})(v\d+)?")


def feed_url(categories: list[str]) -> str:
    return RSS.format(cats="+".join(categories))


def parse_rss(text: str) -> list[dict[str, Any]]:
    """항목마다 arxiv_id, url(초록 페이지), title, abstract, announce_type, categories, published(발표일), authors."""
    out = []
    for e in feedparser.parse(text).entries:
        desc = e.get("summary") or e.get("description") or ""
        ann = e.get("arxiv_announce_type") or (_ANN.search(desc).group(1) if _ANN.search(desc) else None)
        parts = _ABS.split(desc, maxsplit=1)
        abstract = (parts[1] if len(parts) == 2 else desc).strip()
        m = _ID.search(e.get("link") or e.get("id") or "")
        if not m:
            continue
        ts = e.get("published_parsed")
        out.append({"arxiv_id": m.group(1), "url": f"https://arxiv.org/abs/{m.group(1)}",
                    "title": " ".join((e.get("title") or "").split()), "abstract": " ".join(abstract.split()),
                    "announce_type": (ann or "").lower() or None,
                    "categories": [t.get("term") for t in e.get("tags") or [] if t.get("term")],
                    "published": datetime(*ts[:6], tzinfo=UTC) if ts else None,
                    "authors": e.get("author") or None})
    return out


def parse_api(text: str) -> tuple[int | None, list[dict[str, Any]]]:
    """공식 API(Atom) 응답: (전체 건수, 항목). 프로브가 주말 빈 피드 대신 최근 논문을 보여 줄 때만 쓴다."""
    feed = feedparser.parse(text)
    total = feed.feed.get("opensearch_totalresults")
    rows = []
    for e in feed.entries:
        m = _ID.search(e.get("id") or "")
        if not m:
            continue
        ts = e.get("published_parsed")
        rows.append({"arxiv_id": m.group(1), "url": f"https://arxiv.org/abs/{m.group(1)}",
                     "title": " ".join((e.get("title") or "").split()),
                     "abstract": " ".join((e.get("summary") or "").split()), "announce_type": "new",
                     "categories": [t.get("term") for t in e.get("tags") or [] if t.get("term")],
                     "published": datetime(*ts[:6], tzinfo=UTC) if ts else None, "authors": e.get("author")})
    return (int(total) if total and str(total).isdigit() else None), rows
