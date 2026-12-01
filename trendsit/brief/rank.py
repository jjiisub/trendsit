"""편집장 입력 순서(ADMIN_설계 3장, 12/1 B단계).

mode lexicographic(기본) = 지금 규칙 그대로: select.score_key(묶기 점수 → 관심 유사도 → cluster_id). 결과가 한 칸도 다르지 않다.
mode weighted = 관리 화면에서 저장할 때만: 다섯 기준을 0~1로 맞춘 뒤 가중합(동점은 score_key). 화면 미리보기도 같은 함수.

기준(0~1)
- relevance 관련성: 구성원 관련성 등급의 최고(높음 1, 중간 0.5, 낮음 0)
- sources 독립 출처: 구성원의 서로 다른 출처(사이트) 수, 3곳 이상 1
- interest 관심 유사도: (코사인 − 0.45) / 0.20, 0~1로 자름
- recency 최신성: 1 − (주 마지막 날 − 가장 새 구성원 날짜) / 7일
- priority 소스 우선순위: 구성원 소스 중 최고(높음 1, 보통 0.5, 낮음 0)

weekly 선별 단계가 묶음 전체의 특징을 data/admin/rank_features/<주>.json에 남긴다(관리 화면 미리보기 재료, LLM 없음).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

KEYS = ("relevance", "sources", "interest", "recency", "priority")
REL = {"high": 1.0, "mid": 0.5, "low": 0.0}
PRIO = {"high": 1.0, "normal": 0.5, "low": 0.0}


@dataclass
class Features:
    cluster_id: int
    label: str
    score: float
    sim: float
    relevance: float
    sources: float
    interest: float
    recency: float
    priority: float
    sites: list[str]
    latest: str | None
    channels: dict[str, int]


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def features(cands: Sequence[Any], members: dict[str, Any], week_end: date,
             priority_of: dict[str, str] | None = None) -> list[Features]:
    """후보(select.Candidate) 전부의 특징. priority_of = 사이트 이름 → high/normal/low(없으면 보통)."""
    priority_of = priority_of or {}
    out = []
    for c in cands:
        ms = [members[k] for k in c.members if k in members]
        sites = sorted({str((m.source or {}).get("site") or m.channel) for m in ms if m.channel != "github"})
        dates = sorted(str(d)[:10] for m in ms if (d := (m.source or {}).get("date")))
        latest = dates[-1] if dates else None
        rec = 0.0
        if latest:
            try:
                rec = _clamp(1 - (week_end - date.fromisoformat(latest)).days / 7)
            except ValueError:
                rec = 0.0
        sim = float(c.sim or 0.0)
        out.append(Features(
            cluster_id=c.cluster_id, label=c.label, score=float(c.score), sim=round(sim, 4),
            relevance=max((REL.get(m.relevance, 0.0) for m in ms), default=0.0),
            sources=min(len(sites), 3) / 3, interest=round(_clamp((sim - 0.45) / 0.2), 4), recency=round(rec, 4),
            priority=max((PRIO.get(priority_of.get(s, "normal"), 0.5) for s in sites), default=0.5),
            sites=sites, latest=latest, channels=dict(c.channels)))
    return out


def lexi_key(f: Features) -> tuple[float, float, int]:
    """select.score_key와 같은 순서(특징 파일만으로 지금 순서를 다시 만든다)."""
    return (-f.score, -f.sim, f.cluster_id)


def weighted(f: Features, w: dict[str, int | float]) -> float:
    total = sum(float(w.get(k, 0)) for k in KEYS) or 1.0
    return sum(float(w.get(k, 0)) * getattr(f, k) for k in KEYS) / total


def order(feats: Sequence[Features], mode: str, w: dict[str, int | float] | None) -> list[Features]:
    if mode != "weighted" or not w:
        return sorted(feats, key=lexi_key)
    return sorted(feats, key=lambda f: (-round(weighted(f, w), 9), *lexi_key(f)))


def order_candidates(cands: Sequence[Any], feats: Sequence[Features], cfg: Any) -> list[Any]:
    """select가 부른다. cfg = BriefConfig.select.rank. lexicographic이면 score_key 정렬과 같다."""
    from .select import score_key

    if cfg is None or cfg.mode != "weighted":
        return sorted(cands, key=score_key)
    by = {c.cluster_id: c for c in cands}
    return [by[f.cluster_id] for f in order(feats, "weighted", cfg.weights.model_dump())]


# ---------- 특징 파일 ----------
def features_dir() -> Path:
    from ..core import overlay

    return overlay.admin_dir() / "rank_features"


def save(week: str, feats: Sequence[Features], extra: dict[str, Any], d: Path | None = None) -> Path:
    from ..core.overlay import write_atomic

    d = d or features_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{week}.json"
    write_atomic(p, json.dumps({"week": week, **extra, "clusters": [asdict(f) for f in feats]}, ensure_ascii=False))
    return p


def load(week: str, d: Path | None = None) -> tuple[list[Features], dict[str, Any]] | None:
    p = (d or features_dir()) / f"{week}.json"
    if not p.exists():
        return None
    raw = json.loads(p.read_text(encoding="utf-8"))
    feats = [Features(**x) for x in raw.pop("clusters")]
    return feats, raw
