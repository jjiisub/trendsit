"""관리 화면 덮어쓰기 중 키워드·소스 밖의 것(12/1 B단계): 순서 기준·토픽 수(brief.yaml), 알림(notify.yaml).

overlay.py와 같은 규칙: 저장소 기본값(config/brief.yaml, config/ops.yaml)은 그대로 두고 바꾼 칸만 관리 폴더에 둔다.
파일이 없으면 기본값 그대로(같은 dict). config.load()가 overlay.merge를 거쳐 여기 merge_brief·merge_ops를 부른다.

- brief.yaml  topics_max(한 주 토픽 수 상한), rank(mode lexicographic | weighted, weights 여섯 칸 0~100, articles는 없으면 0)
              → BriefConfig.select.topics.max, select.rank
- notify.yaml on_publish, on_nightly_failure → OpsConfig.push의 같은 칸
"""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RANK_KEYS = ("relevance", "sources", "articles", "interest", "recency", "priority")
TOPICS_MIN, TOPICS_HARD_MAX = 4, 20  # 화면에서 고를 수 있는 범위(상한은 편집장 입력 수를 넘지 않게 merge에서 다시 자름)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RankWeights(_Strict):
    relevance: int = Field(ge=0, le=100)
    sources: int = Field(ge=0, le=100)
    articles: int = Field(default=0, ge=0, le=100)  # 12/2 추가(옛 저장값에는 없음 → 0)
    interest: int = Field(ge=0, le=100)
    recency: int = Field(ge=0, le=100)
    priority: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _sum(self) -> RankWeights:
        if sum(getattr(self, k) for k in RANK_KEYS) <= 0:
            raise ValueError("가중치 합이 0")
        return self


class UserRank(_Strict):
    mode: Literal["lexicographic", "weighted"] = "lexicographic"
    weights: RankWeights | None = None

    @model_validator(mode="after")
    def _need(self) -> UserRank:
        if self.mode == "weighted" and self.weights is None:
            raise ValueError("weighted에는 weights가 필요")
        return self


class UserBrief(_Strict):
    version: Literal[1] = 1
    topics_max: int | None = Field(default=None, ge=TOPICS_MIN, le=TOPICS_HARD_MAX)
    rank: UserRank | None = None


class UserNotify(_Strict):
    version: Literal[1] = 1
    on_publish: bool | None = None
    on_nightly_failure: bool | None = None


def merge_brief(data: dict[str, Any], user: UserBrief) -> dict[str, Any]:
    out = copy.deepcopy(data)
    sel = out.setdefault("select", {})
    if user.topics_max is not None:
        topics = sel.setdefault("topics", {})
        cap = int(sel.get("max_candidates") or TOPICS_HARD_MAX)
        topics["max"] = min(user.topics_max, cap)
        topics["min"] = min(int(topics.get("min") or 1), topics["max"])
    if user.rank is not None:
        sel["rank"] = user.rank.model_dump(exclude_none=True)
    return out


def merge_ops(data: dict[str, Any], user: UserNotify) -> dict[str, Any]:
    out = copy.deepcopy(data)
    push = out.setdefault("push", {})
    for k in ("on_publish", "on_nightly_failure"):
        v = getattr(user, k)
        if v is not None:
            push[k] = v
    return out
