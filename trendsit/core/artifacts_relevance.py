"""관련성 판정(relevance_judge) 스키마. artifacts_text.py에서 나눠 옮겼고, 등록(INPUTS·OUTPUTS)과 재노출은 artifacts_text.py가 한다."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from .artifacts import Document, RoleInput, RoleOutput


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- relevance_judge (관련성 판정, 기획 121 R. filter.yaml relevance_v2.judge가 켜졌을 때만) ----------
DropType = Literal["홍보·고객사례", "투자·주가·실적", "행사·채용·수상", "정책·사회발언", "비AI산업", "기술외", "비AI개발",
                   "지역소식", "언급만", "로봇·하드웨어", "과학·연구AI", "서비스공지", "본문이상"]


class KeywordDef(Strict):
    id: str
    name: str
    definition: str = Field(description="정의(+해당하는 글)")
    exclude: str = Field(default="", description="해당 안 하는 글")


class RelevanceJudgeInput(RoleInput):
    keywords: list[KeywordDef]  # 앞에 두어 글마다 같은 앞부분(캐시)
    title: str
    source_name: str
    date: str = Field(description="한국 시간 날짜")
    url: str | None = None
    body: Document  # id = it:{item_id}. 본문 앞 300자(영상은 설명)


class RelevanceVerdict(RoleOutput):
    reason: str = Field(description="판정 순서 번호를 앞에 둔 근거 한 줄(예: '2: …')")
    label: Literal["keep", "drop"]
    keyword_ids: list[str] = Field(default=[], description="keep이면 해당 키워드 id(주된 것 먼저)")
    drop_types: list[DropType] = Field(default=[], description="drop이면 유형 1개 이상")
    unsure: bool = Field(default=False, description="망설였으면 true")

    @classmethod
    def fallback(cls, reason: str, inp: RelevanceJudgeInput) -> Self:
        """판정 실패는 keep(놓친 글은 되돌릴 수 없고, 카드 단계 relevance가 한 번 더 거른다)."""
        return cls(reason=f"대체 출력: {reason}", label="keep", unsure=True, log=f"관련성 판정 실패({reason})",
                   attention=True)
