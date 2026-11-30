"""sources.yaml·link_kinds.yaml 스키마. config.py에서 나눠 옮겼고 config.py가 같은 이름으로 다시 내보낸다.

core/config.py를 가져오지 않는다(config.py가 이 파일을 등록할 수 있게 순환 가져오기를 피함).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- sources.yaml ----------
class Backfill(Strict):
    method: Literal["rss_only", "list_pages", "day_archive"]
    url_template: str | None = Field(default=None, pattern=r"^https?://")
    page_template: str | None = Field(default=None, pattern=r"^https?://")  # list_pages의 2페이지부터
    max_pages: int = Field(default=50, ge=1, le=200)
    archive_tz: Literal["kst", "utc"] = "kst"  # day_archive의 날짜 기준. utc면 한국 시간 시작일의 전날부터 읽는다
    pages_per_day: int | None = Field(default=None, ge=1, le=50)  # day_archive에서 날짜당 읽을 페이지 수. 없으면 끝까지(max_pages)
    note: str | None = None

    @model_validator(mode="after")
    def _template(self) -> Backfill:
        if self.method == "rss_only":
            return self
        if not self.url_template:
            raise ValueError(f"{self.method}에는 url_template이 필요함")
        if self.method == "day_archive" and not any(k in self.url_template for k in ("{date}", "{d}")):
            raise ValueError("day_archive의 url_template에는 날짜 자리({date} 또는 {yyyy}/{Mon}/{d})가 필요함")
        return self


class ArxivOptions(Strict):
    """arXiv 분류별 새 논문(공식 RSS rss.arxiv.org, 하루 한 번 갱신). 양 제어는 분류와 하루 최대 건수."""
    categories: list[Annotated[str, Field(pattern=r"^[a-z-]+(\.[A-Za-z-]+)?$")]] = Field(min_length=1, max_length=10)
    announce_types: list[Literal["new", "cross", "replace", "replace-cross"]] = ["new"]  # 기본은 처음 나온 논문만
    max_per_day: int = Field(default=15, ge=1, le=100)  # 발표일마다 키워드 점수 상위 몇 건까지 저장


class HackerNewsOptions(Strict):
    """Hacker News(공식 검색 API hn.algolia.com, 키 없음). 양 제어는 점수 문턱과 하루 최대 건수."""
    min_points: int = Field(default=150, ge=10, le=5000)
    max_per_day: int = Field(default=10, ge=1, le=100)  # 게시일마다 키워드 통과 우선, 점수 높은 순
    include_self_posts: bool = False  # Ask HN 등 원문 링크 없는 글(본문은 HN 글 자체)


NEW_FETCH = ("arxiv", "hackernews")  # 11/30 추가 유형. enabled를 적지 않으면 꺼져 있다


class TextSource(Strict):
    id: str
    name: str
    kind: Literal["primary", "curation", "news"]
    feed: str | None = Field(default=None, pattern=r"^https?://")
    # list_origin: RSS를 쓰지 않고 날짜별 목록(backfill.day_archive)에서 제목, 원문 링크를 모은 뒤 본문은 원문 링크에서(GeekNews)
    # arxiv, hackernews: 공식 피드·API를 코드가 만든다(feed 없음). 유형 표는 docs/handoff/SOURCES_유형.md
    fetch: Literal["feed_full", "feed_summary", "feed_title", "list_origin", "arxiv", "hackernews"]
    backfill: Backfill = Backfill(method="rss_only")
    request_interval_s: float | None = Field(default=None, ge=1, le=60)  # 이 소스 도메인의 요청 간격(기본 1초)
    enabled: bool | None = None  # 없으면 기존 유형은 켜짐, 새 유형(NEW_FETCH)은 꺼짐
    priority: Literal["high", "normal", "low"] = "normal"  # 관리 화면 우선순위(정렬 2단계 재료). 수집에는 영향 없음
    arxiv: ArxivOptions | None = None
    hackernews: HackerNewsOptions | None = None
    note: str | None = None

    @property
    def is_enabled(self) -> bool:
        return self.enabled if self.enabled is not None else self.fetch not in NEW_FETCH

    @model_validator(mode="after")
    def _mode(self) -> TextSource:
        for name in NEW_FETCH:
            if (getattr(self, name) is not None) != (self.fetch == name):
                raise ValueError(f"{name} 설정은 fetch: {name}일 때만, 그리고 그때는 반드시 있어야 함")
        if self.fetch in NEW_FETCH:
            if self.feed is not None:
                raise ValueError(f"{self.fetch}는 feed를 쓰지 않음(공식 주소를 코드가 만든다)")
            if self.backfill.method != "rss_only":
                raise ValueError(f"{self.fetch}는 백필 방법을 받지 않음(rss_only)")
            return self
        if self.fetch == "list_origin":
            if self.feed is not None:
                raise ValueError("list_origin은 RSS(feed)를 쓰지 않음")
            if self.backfill.method != "day_archive":
                raise ValueError("list_origin은 날짜별 목록(day_archive)으로 받음(매일 수집과 백필 모두)")
        elif self.feed is None:
            raise ValueError(f"{self.fetch}에는 feed가 필요함")
        return self


class VideoBackfill(Strict):
    method: Literal["rss_only", "channel_listing"]
    max_videos: int = Field(default=60, ge=1, le=500)
    note: str | None = None


class VideoSource(Strict):
    id: str
    name: str
    channel_id: str = Field(pattern=r"^UC[\w-]{22}$")
    feed: str = Field(pattern=r"^https?://")
    backfill: VideoBackfill = VideoBackfill(method="rss_only")
    enabled: bool = True  # 관리 화면에서 끌 수 있다(끄면 수집하지 않음)
    priority: Literal["high", "normal", "low"] = "normal"
    note: str | None = None

    @property
    def is_enabled(self) -> bool:
        return self.enabled


class Trending(Strict):
    source: Literal["github_trending_page"]
    url: str = Field(pattern=r"^https://github\.com/trending")


class TrackedRepo(Strict):
    repo: str = Field(pattern=r"^[\w.-]+/[\w.-]+$")


class GithubConfig(Strict):
    trending: Trending
    tracked: list[TrackedRepo]


class SourcesConfig(Strict):
    text: list[TextSource]
    video: list[VideoSource]
    github: GithubConfig

    @model_validator(mode="after")
    def _unique(self) -> SourcesConfig:
        ids = [s.id for s in self.text] + [s.id for s in self.video]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(f"소스 id 중복: {', '.join(sorted(dup))}")
        return self


# ---------- link_kinds.yaml ----------
class KindRule(Strict):
    domains: list[str] = []
    path_contains: list[str] = []  # 도메인이 달라도 경로에 이 문자열이 있으면 이 종류


class LinkKindsConfig(Strict):
    kinds: dict[str, KindRule]
    default: str

    @model_validator(mode="after")
    def _kinds(self) -> LinkKindsConfig:
        if not self.kinds:
            raise ValueError("kinds가 비어 있음")
        return self

