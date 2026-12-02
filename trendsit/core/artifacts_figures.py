"""작성자 출력의 선택 칸(2026-12-02, 상세 본문 추천안 R 2단계): 절의 문장 속 수치 그림 `figures[]`와 본문 앞 '한눈에' `glance[]`.
'한눈에'는 같은 날 핵심 수치(head_tiles)에 합쳐 없앴다. GlanceLine은 옛 데이터 호환(이미 쓴 7편을 읽기)으로만 남는다.

모델은 유형·원문 인용 구절·값만 내고, 그림은 사이트 빌드가 그린다(모델이 SVG를 그리지 않음). 지켜져야 하는 것(인용이 본문의
부분 문자열, 그림의 모든 숫자가 인용 안에, 출처, 위치·모양, 값의 글자 그대로)은 brief/figures.py의 코드 검사 V1~V5가 지키고,
통과 못 한 그림·줄은 버린다(글은 그대로 발행). 칸이 없던 지난 글은 빈 목록(기본값)이라 화면이 그대로다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FigureKind = Literal["compare", "funnel", "share", "scale", "rank", "change", "date", "facts"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FigureRow(_Strict):
    label: str = Field(description="대상·항목 이름(짧게). date면 사건 이름")
    values: list[str] = Field(min_length=1, max_length=3,
                              description="원문 표기 그대로의 값. compare는 cols 순서대로, change는 [이전, 이후], date는 [YYYY-MM-DD], 나머지는 [값]")
    em: bool = Field(default=False, description="제목이 말하는 값 하나에만 true")


class Figure(_Strict):
    quotes: list[str] = Field(min_length=1, max_length=5, description="값을 받친 원문 구절. 이 페이지 summary·단락 문장의 부분 문자열 그대로. 가장 먼저 채움")
    kind: FigureKind
    after: int = Field(ge=0, description="이 절 paragraphs의 몇 번째 단락 뒤(0부터)")
    title: str = Field(description="원문 값으로 쓴 발견 한 줄. 값끼리 계산한 새 수치 금지")
    note: str = Field(default="", description="조건·분모 등 짧은 메모(명사형)")
    cols: list[str] = Field(default_factory=list, max_length=3, description="compare일 때만 지표 이름, 그 밖에는 []")
    rows: list[FigureRow] = Field(min_length=1, max_length=6)
    refs: list[str] = Field(min_length=1, max_length=3, description="인용 구절이 든 단락의 근거 id")


class GlanceLine(_Strict):
    quotes: list[str] = Field(min_length=1, max_length=3, description="summary·단락 문장의 부분 문자열 그대로. 가장 먼저 채움")
    lead: str = Field(description="원문 표기 그대로의 값(전후면 '이전 → 이후') 또는 '미정' 같은 상태. head_tiles 값과 겹치지 않게")
    text: str = Field(description="lead가 무엇인지 한 줄(명사형). 인용에 없는 수치 금지")
    refs: list[str] = Field(min_length=1, max_length=3)
