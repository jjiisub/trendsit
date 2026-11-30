"""관련성 판정 고도화(기획 121 R) 부품: 꼬리 문구 제거, 별칭 덧붙이기, 기준 문서 정의 쿼리, BM25 상대 점수, 판정.

설정은 `config/filter.yaml`의 `relevance_v2`. enabled false면 운영 코드는 이 모듈의 판정을 쓰지 않는다(지금 동작 그대로).
재생 벤치(`eval/relevance_bench.py`)도 같은 함수를 쓴다.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from functools import lru_cache

from ..core.config import FilterConfig, KeywordsConfig, RelevanceV2


@lru_cache(maxsize=64)
def _compiled(patterns: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [re.compile(p) for p in patterns]


def strip_boilerplate(text: str | None, patterns: Sequence[str]) -> str:
    """꼬리 문구(서명·자동 문구)를 지운다. 패턴이 없으면 그대로."""
    text = text or ""
    for p in _compiled(tuple(patterns)):
        text = p.sub("", text)
    return text


def keywords_with_aliases(kw: KeywordsConfig, extra: dict[str, list[str]]) -> KeywordsConfig:
    """keywords.yaml 별칭에 extra를 덧붙인 사본(원본은 그대로). 없는 keyword_id는 무시하지 않고 오류."""
    ids = {k.id for k in kw.keywords}
    unknown = sorted(set(extra) - ids)
    if unknown:
        raise ValueError(f"relevance_v2.extra_aliases에 없는 키워드: {', '.join(unknown)}")
    data = kw.model_dump()
    for k in data["keywords"]:
        add = [a for a in extra.get(k["id"], []) if a not in k["aliases"]]
        k["aliases"] = k["aliases"] + add
    return KeywordsConfig.model_validate(data)


def criteria_interests(v2: RelevanceV2, with_not: bool = False) -> dict[str, str]:
    """keyword_id → 쿼리 문구. with_not이면 '해당 안 함: …'을 붙인다(리랭커용)."""
    out = {}
    for k, x in v2.interests.items():
        out[k] = f"{x.text}. 해당 안 함: {x.not_}" if with_not and x.not_ else x.text
    return out


def interests_for(cfg: FilterConfig) -> list[tuple[str, str]]:
    """임베딩 쿼리: relevance_v2가 켜져 있고 정의가 있으면 그것, 아니면 filter.yaml interests."""
    v2 = cfg.relevance_v2
    if v2.enabled and v2.interests:
        return list(criteria_interests(v2).items())
    return [(x.keyword_id, x.text) for x in cfg.interests]


def thresholds(cfg: FilterConfig) -> tuple[float, float]:
    v2 = cfg.relevance_v2
    if not v2.enabled:
        return cfg.drop_below, cfg.rescue_above
    return (v2.drop_below if v2.drop_below is not None else cfg.drop_below,
            v2.rescue_above if v2.rescue_above is not None else cfg.rescue_above)


def decide(keyword_status: str, keyword_reason: str | None, score: float, drop_below: float, rescue_above: float,
           rescue_excluded: bool) -> tuple[str, str]:
    """운영 decide()와 같은 규칙 + rescue_excluded(제외어 탈락도 점수로 되살림, 이유 rescued_excluded)."""
    if keyword_status == "pass":
        return ("keep", "keyword_pass") if score >= drop_below else ("drop", "low_similarity")
    excluded = bool(keyword_reason and keyword_reason.startswith("excluded:"))
    if excluded and not rescue_excluded:
        return "drop", keyword_reason or "excluded"
    if score >= rescue_above:
        return "keep", "rescued_excluded" if excluded else "rescued"
    return "drop", keyword_reason or "no_keyword"


# ---------- BM25 상대 점수(V3) ----------
_TOKEN = re.compile(r"[A-Za-z0-9]+|[가-힣]+")


def tokens(text: str) -> list[str]:
    """영어·숫자는 단어(소문자), 한국어는 글자 2개씩(조사가 붙어도 겹치게)."""
    out: list[str] = []
    for tok in _TOKEN.findall((text or "").lower()):
        out.extend([tok] if tok.isascii() else ([tok[i:i + 2] for i in range(len(tok) - 1)] or [tok]))
    return out


def bm25_relative(docs: Sequence[str], days: Sequence[str], queries: Sequence[str], k1: float = 1.5,
                  b: float = 0.75) -> list[float]:
    """글마다 max_q(BM25(q, 글) / 그날 글들 중 그 q의 최고점). IDF는 docs 전체로."""
    toks = [tokens(d) for d in docs]
    n = len(toks)
    avg = sum(len(t) for t in toks) / max(n, 1)
    df: Counter[str] = Counter()
    for t in toks:
        df.update(set(t))
    idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
    tfs = [Counter(t) for t in toks]
    qtoks = [set(tokens(q)) for q in queries]

    def score(qi: int, di: int) -> float:
        tf, ln = tfs[di], len(toks[di])
        s = 0.0
        for w in qtoks[qi]:
            f = tf.get(w, 0)
            if f:
                s += idf[w] * f * (k1 + 1) / (f + k1 * (1 - b + b * ln / max(avg, 1)))
        return s

    raw = [[score(qi, di) for qi in range(len(queries))] for di in range(n)]
    best: dict[tuple[str, int], float] = {}
    for di, d in enumerate(days):
        for qi in range(len(queries)):
            best[(d, qi)] = max(best.get((d, qi), 0.0), raw[di][qi])
    return [max((raw[di][qi] / best[(days[di], qi)] if best[(days[di], qi)] else 0.0) for qi in range(len(queries)))
            for di in range(n)]
