"""brief.yaml(S5 소유) 스키마. 토픽 수, 문턱값, 상한, 라운드 같은 조정값은 모두 여기(S5_TASK 5.11).

core/config.py를 가져오지 않는다(config.py가 이 파일을 등록할 수 있게 순환 가져오기를 피함).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceCfg(_Strict):
    max_tokens_per_topic: int = Field(ge=1000)
    max_refs_per_paragraph: int = Field(ge=1, le=6)
    video_relevance_high: float = Field(gt=0, le=1)


class AliasesCfg(_Strict):
    fuzz_min_score: float = Field(ge=50, le=100)
    transliteration: dict[str, str] = {}  # 영문 낱말 → 한글 음차(작성자 출력·묶기 이름 신호의 표기 맞춤, 리뷰 R11)
    term_watch: dict[str, str] = {}  # 치환 없이 탐지만(일반 낱말과 겹치는 음차, 용어 표기 (d)-4)


class Thresholds(_Strict):
    auto: float = Field(gt=0, le=1)
    border: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def _order(self) -> Thresholds:
        if self.border >= self.auto:
            raise ValueError("border는 auto보다 작아야 함")
        return self


class DecideCfg(_Strict):
    max_calls_per_week: int = Field(ge=0)
    min_confidence: float = Field(ge=0, le=1)
    # 기말 레인 C(묶기 고도화). 기본값은 이전 동작 그대로
    cannot_min_confidence: float | None = Field(default=None, ge=0, le=1)  # 다르다(cannot-link)의 확신 문턱. None = min_confidence
    role: Literal["decide", "decide_event", "decide_event_v2"] = "decide"  # decide_event: 같은 사건 기준 지시문 + 날짜·매체 입력
    auto_role: Literal["decide", "decide_event", "decide_event_v2"] | None = None  # auto 구간에서 넘어온 쌍(auto_route)의 역할. None = role
    # border 구간(border~auto) 쌍 중 auto_role로 판정할 범위: none / same_source(같은 매체) / same_form(채널·언어 같음) / all
    auto_role_border: Literal["none", "same_source", "same_form", "all"] = "none"
    auto_role_name: bool = False  # 이름 공유 경로(name_border~border) 쌍에도 같은 범위 규칙을 쓴다


class PastCfg(_Strict):
    top_k: int = Field(ge=1)
    weeks_back: int = Field(ge=1)


class ClusterCfg(_Strict):
    thresholds: Thresholds
    name_border: float = Field(gt=0, le=1)
    generic_names: list[str]
    broad_keywords: list[str]
    alias_decide_max: int = Field(ge=0)
    embed_text: Literal["card", "body"]
    # 기말 레인 C: auto 구간(같은 채널, auto 이상)의 처리. auto = 자동 병합(이전 동작) / same_source = 같은 매체 쌍만 decide /
    # all = 전부 decide. near_dup 이상은 어느 쪽이든 자동 병합
    auto_route: Literal["auto", "same_source", "all"] = "auto"
    near_dup: float = Field(default=1.01, gt=0, le=1.01)
    reviewed_suspicious: list[str] = []
    max_cluster_size: int = Field(ge=2)
    decide: DecideCfg
    past: PastCfg


class TopicsCfg(_Strict):
    min: int = Field(ge=1)
    max: int = Field(ge=1)


class VideoSlotCfg(_Strict):
    min: int = Field(ge=0)
    relevance_min: float = Field(ge=0, le=1)


class RankWeightsCfg(_Strict):
    relevance: int = Field(default=50, ge=0, le=100)
    sources: int = Field(default=25, ge=0, le=100)
    articles: int = Field(default=0, ge=0, le=100)  # 다룬 글 수(12/2 추가, 기본 0이라 기존 비율 그대로)
    interest: int = Field(default=15, ge=0, le=100)
    recency: int = Field(default=5, ge=0, le=100)
    priority: int = Field(default=5, ge=0, le=100)


class RankCfg(_Strict):
    """편집장 입력 순서(brief/rank.py). lexicographic = 지금 규칙(score_key) 그대로. weighted는 관리 화면에서 저장할 때만."""

    mode: Literal["lexicographic", "weighted"] = "lexicographic"
    weights: RankWeightsCfg = RankWeightsCfg()


class SelectCfg(_Strict):
    max_candidates: int = Field(ge=1)
    topics: TopicsCfg
    rank: RankCfg = RankCfg()
    video_slot: VideoSlotCfg
    lead: Literal[1]
    featured_repos_max: int = Field(ge=0)


class HighlightsCfg(_Strict):
    summary: int
    per_paragraph: int
    page: tuple[int, int]


class WriteInputCfg(_Strict):
    text_chars: int = Field(ge=100)
    transcript_chars: int = Field(ge=100)


class SummaryCfg(_Strict):
    sentences: tuple[int, int]
    chars_max: int


class SectionsCfg(_Strict):
    single_source: tuple[int, int]
    multi_source: tuple[int, int]


class ParagraphsCfg(_Strict):
    per_section: tuple[int, int]
    sentences_max: int
    chars_max: int


class TableCfg(_Strict):
    rows: tuple[int, int]
    cols: tuple[int, int]


class RetryFailedCfg(_Strict):
    rounds: int = Field(ge=0)
    wait_sec: int = Field(ge=0)


class FiguresCfg(_Strict):
    """작성자 선택 칸(2026-12-02 상세 본문 R 2단계): 페이지 그림 상한, '한눈에' 줄 상한. 0이면 칸을 쓰지 않음."""
    page_max: int = Field(default=0, ge=0)
    glance_max: int = Field(default=0, ge=0)


class WriteCfg(_Strict):
    input: WriteInputCfg
    summary: SummaryCfg
    sections: SectionsCfg
    paragraphs: ParagraphsCfg
    heading_chars_max: int
    head_tiles_max: int
    tiles_per_section: tuple[int, int]
    visuals_max: int
    visuals_target: tuple[int, int]
    bars_items: tuple[int, int]
    table: TableCfg
    slides_max: int
    video_secs_max: int
    highlights: HighlightsCfg
    figures: FiguresCfg = FiguresCfg()
    retry_failed: RetryFailedCfg  # S9(015 흡수): weekly 작성 단계 뒤 LLMError failed 토픽 재시도

    def sections_for(self, n_sources: int) -> tuple[int, int]:
        """작성자 sections 개수 범위: 근거 소스가 둘 이상이면 multi_source."""
        return self.sections.multi_source if n_sources > 1 else self.sections.single_source


class ReviewCfg(_Strict):
    max_rounds: int = Field(ge=1, le=3)
    same_issue_repeat_to_check: int = Field(ge=1)
    duplicate_point_similarity: float = Field(gt=0, le=1)


class BriefConfig(_Strict):
    evidence: EvidenceCfg
    aliases: AliasesCfg
    cluster: ClusterCfg
    select: SelectCfg
    write: WriteCfg
    review: ReviewCfg
