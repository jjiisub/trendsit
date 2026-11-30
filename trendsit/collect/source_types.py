"""소스 유형의 닫힌 목록(11/30). 프로브와 문서(docs/handoff/SOURCES_유형.md)가 이 표를 쓴다.

유형은 "어떻게 받아 어떤 칸으로 정규화하는가"다. sources.yaml의 fetch 값(또는 github, video 절)과 짝이 있고,
LLM 없이 코드가 수집한다. 여기 없는 모양(피드 없는 웹페이지 등)은 등록하지 않는다(프로브가 거절).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceType:
    id: str
    title: str
    config: str  # sources.yaml에서의 모양
    required: tuple[str, ...]  # 필수 칸
    options: tuple[str, ...]  # 유형별 설정(양 제어 포함)
    detect: str  # 프로브가 판별하는 규칙
    normalize: dict[str, str]  # 정규화 칸 → 어디서
    status: str  # 기존 | 새로(기본 꺼짐) | 기존·코드 전용
    probe_registrable: bool  # 프로브가 "등록 가능"을 낼 수 있는가(사이트 전용 파서가 필요하면 False)


TYPES: tuple[SourceType, ...] = (
    SourceType(
        "feed_full", "본문 포함 RSS/Atom", "text[].fetch: feed_full", ("id", "name", "kind", "feed"),
        ("backfill(rss_only | day_archive + 사이트 파서)", "request_interval_s"),
        "응답이 피드 + 최근 항목의 content 본문이 1,500자 이상인 비율 60% 이상(300~1,200자 발췌 피드 오인 방지)",
        {"제목": "entry.title", "URL": "entry.link", "발행 시각": "published/updated(없으면 추정 표시)",
         "본문": "entry.content(HTML→텍스트)", "요약": "entry.summary"},
        "기존", True),
    SourceType(
        "feed_link", "요약·제목만 있는 RSS/Atom, 본문은 링크에서 추출", "text[].fetch: feed_summary | feed_title",
        ("id", "name", "kind", "feed"), ("backfill(rss_only | list_pages + 사이트 파서)", "request_interval_s"),
        "응답이 피드 + 본문 비율 60% 미만. 요약이 있으면 feed_summary, 없으면 feed_title",
        {"제목": "entry.title", "URL": "entry.link", "발행 시각": "published(없으면 글 페이지 메타데이터)",
         "본문": "원문 페이지 trafilatura(robots 확인)", "요약": "entry.summary"},
        "기존", True),
    SourceType(
        "list_origin", "날짜별 목록 + 원문 링크(GeekNews)", "text[].fetch: list_origin + backfill.day_archive",
        ("id", "name", "kind", "backfill.url_template", "사이트 파서(sites/)"), ("pages_per_day", "request_interval_s"),
        "주소 패턴(news.hada.io). 새 사이트는 파서 코드가 있어야 해서 프로브는 등록 가능을 내지 않음",
        {"제목": "목록 행", "URL": "토픽 URL", "발행 시각": "목록 time", "본문": "원문 링크 trafilatura",
         "요약": "목록 요약 앞부분(소스 요약)"},
        "기존·코드 전용", False),
    SourceType(
        "arxiv", "arXiv 분류별 새 논문(공식 RSS)", "text[].fetch: arxiv + arxiv: {categories, ...}",
        ("id", "name", "kind", "arxiv.categories"), ("arxiv.max_per_day(기본 15)", "arxiv.announce_types(기본 new)",
                                                     "enabled(기본 꺼짐)"),
        "주소 패턴(arxiv.org/list|archive|abs, rss.arxiv.org, export.arxiv.org)에서 분류 코드",
        {"제목": "item.title", "URL": "https://arxiv.org/abs/<id>", "발행 시각": "발표일(RSS pubDate)",
         "본문": "초록(PDF 안 받음)", "요약": "없음(초록이 본문)"},
        "새로(기본 꺼짐)", True),
    SourceType(
        "hackernews", "Hacker News 점수 문턱 이상 글(공식 검색 API)", "text[].fetch: hackernews + hackernews: {...}",
        ("id", "name", "kind"), ("hackernews.min_points(기본 150)", "hackernews.max_per_day(기본 10)",
                                 "hackernews.include_self_posts(기본 끔)", "enabled(기본 꺼짐)"),
        "주소 패턴(news.ycombinator.com, hn.algolia.com, hacker-news.firebaseio.com)",
        {"제목": "hit.title", "URL": "HN 토론 페이지(item?id=)", "발행 시각": "created_at_i",
         "본문": "원문 링크 trafilatura(자기 글은 story_text)", "요약": "없음. 점수·댓글 수는 meta"},
        "새로(기본 꺼짐)", True),
    SourceType(
        "github_releases", "추적 레포 릴리스", "github.tracked[].repo", ("repo",), ("없음",),
        "주소 패턴 github.com/<owner>/<repo>(…/releases, releases.atom)",
        {"제목": "<repo> <릴리스 제목>", "URL": "릴리스 페이지", "발행 시각": "updated",
         "본문": "릴리스 노트", "요약": "릴리스 노트 앞 1,000자"},
        "기존", True),
    SourceType(
        "github_trending", "GitHub 트렌딩 주간 페이지", "github.trending", ("url",), ("없음(하나만)",),
        "주소 패턴 github.com/trending", {"제목": "레포 이름·설명", "URL": "레포", "발행 시각": "실행 주차",
                                        "본문": "README 앞 3,000자(키워드 통과 레포만)", "요약": "설명"},
        "기존", False),
    SourceType(
        "youtube_channel", "유튜브 채널(RSS + yt-dlp 메타데이터, 전사는 로컬)", "video[]",
        ("id", "name", "channel_id", "feed"), ("backfill(rss_only | channel_listing)",),
        "주소 패턴(youtube.com/channel/UC…, feeds/videos.xml, /@핸들은 페이지의 rel=alternate 피드)",
        {"제목": "video title", "URL": "watch?v=", "발행 시각": "published", "본문": "없음(전사는 video 단계)",
         "요약": "영상 설명"},
        "기존", True),
)

BY_ID = {t.id: t for t in TYPES}
