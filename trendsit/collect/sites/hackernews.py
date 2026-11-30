"""Hacker News: 공식 검색 API(hn.algolia.com, HN 공식 API 저장소 README가 안내하는 검색). 키 없음.

- 기간·점수 문턱을 서버에서 거른다: search_by_date?tags=story&numericFilters=created_at_i>=A,created_at_i<B,points>=N
- Firebase 공식 API(https://github.com/HackerNews/API, "There is currently no rate limit")는 항목 하나씩이라 쓰지 않는다
- 검색 API의 요청 한도는 공식 문서에서 확인하지 못했다(2026-11-30). 하루 몇 번만 부르고 같은 도메인 1초 간격을 지킨다
- 항목 URL은 HN 토론 페이지, 원문 링크는 origin_candidate(GeekNews와 같은 구조). 같은 원문은 URL 중복 연결이 잇는다
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

API = "https://hn.algolia.com/api/v1/search_by_date"
ITEM = "https://news.ycombinator.com/item?id={id}"
HITS_PER_PAGE = 200
MAX_PAGES = 5


def search_url(start: datetime, end: datetime, min_points: int, page: int = 0) -> str:
    q = {"tags": "story", "hitsPerPage": HITS_PER_PAGE, "page": page,
         "numericFilters": f"created_at_i>={int(start.timestamp())},created_at_i<{int(end.timestamp())},"
                           f"points>={min_points}"}
    return f"{API}?{urlencode(q)}"


def parse_hits(data: dict[str, Any]) -> list[dict[str, Any]]:
    """hit마다 hn_id, url(HN 토론), title, origin_url(없으면 None), points, comments, published, story_text."""
    out = []
    for h in data.get("hits") or []:
        hid = h.get("objectID") or h.get("story_id")
        if not hid or not h.get("title"):
            continue
        ts = h.get("created_at_i")
        out.append({"hn_id": str(hid), "url": ITEM.format(id=hid), "title": h["title"],
                    "origin_url": h.get("url") or None, "points": h.get("points") or 0,
                    "comments": h.get("num_comments") or 0,
                    "published": datetime.fromtimestamp(ts, UTC) if ts else None,
                    "story_text": h.get("story_text") or None, "author": h.get("author")})
    return out
