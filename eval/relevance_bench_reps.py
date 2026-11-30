"""관련성 벤치 추가 절(기획 121 R 추가 질문, 2026-11-30): 키워드 표현(사람 정의·별칭 / 별칭 줄임 / 이름만 / 이름 + 자동 확장)
× 판정 방식(규칙·임베딩·리랭커·LLM·캐스케이드)과 별칭 분석. `eval/relevance_bench.py`가 부른다.

- 표현마다 바뀌는 것: 임베딩·리랭커 쿼리 문구, 별칭 그물(없으면 그물 단계 없음), LLM 프롬프트의 키워드 표(2장·2.1절 자리)
- 모든 표현이 함께 쓰는 것: LLM 프롬프트의 판정 순서·drop 유형 표(시스템 공통 규칙으로 본다), 글 입력, 문턱 고르는 법
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from trendsit.core.config import KeywordsConfig
from trendsit.filter import relevance_v2 as rv2

from .score_relevance import metrics

ROOT = Path(__file__).resolve().parents[1]
EXPAND_DIR = ROOT / "eval" / "fixtures" / "keyword_expand"

# 질문 2) 별칭을 줄인 구성: 키워드마다 이름 + 한영 표기 1~2개(이 벤치에서 정한 실험값)
REDUCED_ALIASES: dict[str, list[str]] = {
    "agent": ["agent", "에이전트"], "coding-agent": ["coding agent", "코딩 에이전트"],
    "mcp-tools": ["MCP", "도구 호출"], "open-weight": ["open-weight", "오픈웨이트"],
    "rag-search": ["RAG", "검색 증강"], "multimodal": ["multimodal", "멀티모달"],
    "reasoning": ["reasoning model", "추론 모델"], "eval": ["benchmark", "벤치마크"],
    "ai-security": ["AI security", "AI 보안"], "frontier-release": ["frontier model", "프런티어 모델"],
    "ai-industry": ["AI industry", "AI 산업"], "dev-practice": ["software engineering", "개발 실무"],
    "ai-general": ["AI", "인공지능"],
}

# 질문 4) 잘못 넣은 별칭(흔한 낱말) 사례
WRONG_ALIASES: list[tuple[str, str]] = [("ai-general", "기술"), ("ai-industry", "시장")]


@dataclass
class Rep:
    key: str
    title: str
    burden: str  # 사람이 하는 일
    queries: dict[str, str]  # 임베딩·리랭커 쿼리
    aliases: KeywordsConfig | None  # None = 별칭 그물 없음
    table: str | None  # LLM 프롬프트의 키워드 표(None = 사람 기준 문서 프롬프트 그대로)


def _kw_from(base: KeywordsConfig, aliases: dict[str, list[str]]) -> KeywordsConfig:
    data = base.model_dump()
    for k in data["keywords"]:
        k["aliases"] = list(dict.fromkeys(aliases.get(k["id"]) or [k["canonical"]]))
    return KeywordsConfig.model_validate(data)


def load_expand(run: int) -> dict[str, dict[str, Any]] | None:
    p = EXPAND_DIR / f"run{run}.json"
    return json.loads(p.read_text(encoding="utf-8"))["keywords"] if p.exists() else None


def _cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def make_reps(kw0: KeywordsConfig, v2: Any) -> list[Rep]:
    names = {k.id: k.canonical for k in kw0.keywords}
    human_q = rv2.criteria_interests(v2)
    kw_human = rv2.keywords_with_aliases(kw0, v2.extra_aliases)
    reps = [
        Rep("human", "(c) 사람이 쓴 정의 + 별칭(keywords.yaml + 보강 별칭)", "이름·정의·별칭 모두 사람",
            human_q, kw_human, None),
        Rep("human_noalias", "사람 정의, 별칭 그물 없음", "이름·정의 사람(별칭 없음)", human_q, None, None),
        Rep("reduced", "사람 정의 + 줄인 별칭(이름 + 한영 표기 1~2개)", "이름·정의 사람, 별칭 2개",
            human_q, _kw_from(kw0, REDUCED_ALIASES), None),
        Rep("name", "(a) 이름만(정의·별칭 없음)", "이름만", dict(names), None,
            "\n".join(["| keyword_id | 이름 |", "|---|---|"] + [f"| `{k}` | {_cell(n)} |" for k, n in names.items()])),
    ]
    for run in (1, 2):
        ex = load_expand(run)
        if not ex:
            continue
        q = {k: f"{ex[k]['definition']}. {ex[k]['include']}" for k in names}
        table = "\n".join(["| keyword_id | 정의 | 해당하는 글 | 해당 안 하는 글 |", "|---|---|---|---|"]
                          + [f"| `{k}` | {_cell(ex[k]['definition'])} | {_cell(ex[k]['include'])} | {_cell(ex[k]['exclude'])} |"
                             for k in names])
        reps.append(Rep(f"auto{run}", f"(b) 이름 + 자동 확장(Claude 생성 {run}회차: 정의·구분·별칭)", "이름만(확장은 시스템)",
                        q, _kw_from(kw0, {k: [names[k], *ex[k]["aliases"]] for k in names}), table))
    return reps


def system_for(human_system: str, rep: Rep) -> str:
    """사람 기준 프롬프트의 2장(키워드 표 + 2.1 확정 해석) 자리를 표현의 표로 바꾼다. 1장의 '2.1절' 언급도 뺀다."""
    if rep.table is None:
        return human_system
    i, j = human_system.index("## 2. 키워드 표"), human_system.index("## 3. 판정 순서")
    s = human_system[:i] + "## 2. 키워드 표\n" + rep.table + "\n\n" + human_system[j:]
    return re.sub(r"정의 해석은 2장 표의 구분 열과 2\.1절\(v1 확정 해석\)을 따른다\.", "정의 해석은 2장 표를 따른다.", s)


# ---------- 문턱·교차 검증(층별 5겹) ----------
def folds(ids: list[int], gold: dict[int, bool], seed: int, k: int = 5) -> list[set[int]]:
    rng = random.Random(seed)
    pos, neg = [i for i in ids if gold[i]], [i for i in ids if not gold[i]]
    rng.shuffle(pos)
    rng.shuffle(neg)
    return [set(pos[f::k] + neg[f::k]) for f in range(k)]


def gate_threshold(train: list[int], gold: dict[int, bool], net: dict[int, bool], score: dict[int, float],
                   recall: float = 0.97) -> float:
    """그물(net) 또는 점수 ≥ t를 통과하는 양성이 recall 이상인 가장 높은 t(통과 글을 가장 적게)."""
    pos = [i for i in train if gold[i]]
    for t in sorted({score[i] for i in train}, reverse=True) + [-1.0]:
        if sum(net[i] or score[i] >= t for i in pos) >= recall * len(pos):
            return t
    return -1.0


def single_threshold(train: list[int], gold: dict[int, bool], score: dict[int, float], target: float = 0.90) -> float:
    """재현율 ≥ target 중 정밀도 최대, 없으면 F1 최대."""
    best, bv = 0.0, None
    for t in sorted({score[i] for i in train}):
        m = metrics([(gold[i], score[i] >= t) for i in train])
        v = (1, m["precision"] or 0) if (m["recall"] or 0) >= target else (0, m["f1"] or 0)
        if bv is None or v > bv:
            best, bv = t, v
    return best


def cv_eval(ids: list[int], gold: dict[int, bool], fit: Any, apply: Any, repeats: int = 5) -> dict[str, float]:
    """fit(train) → 문턱, apply(i, 문턱) → (keep, llm 호출 여부). 5겹 × repeats 평균."""
    P, R, F, C = [], [], [], []
    for rep in range(repeats):
        pred, calls = {}, 0
        for test in folds(ids, gold, 45 + rep):
            th = fit([i for i in ids if i not in test])
            for i in test:
                keep, llm = apply(i, th)
                pred[i] = keep
                calls += llm
        m = metrics([(gold[i], pred[i]) for i in ids])
        P.append(m["precision"] or 0)
        R.append(m["recall"] or 0)
        F.append(m["f1"] or 0)
        C.append(calls)
    n = len(P)
    return {"precision": sum(P) / n, "recall": sum(R) / n, "f1": sum(F) / n, "llm_calls": sum(C) / n}


# ---------- 별칭 분석(질문 3) ----------
def alias_hits(rec: dict[str, Any], kw: KeywordsConfig, patterns: list[str]) -> list[tuple[str, str, str]]:
    """(keyword_id, 별칭, title|body) — 그 글에 걸린 별칭 전부."""
    from trendsit.collect.keywords import BODY_HEAD, _pattern

    title = rec["title"] or ""
    rest = f"{rv2.strip_boilerplate(rec.get('summary_feed'), patterns)}\n" \
           f"{rv2.strip_boilerplate(rec.get('text_head'), patterns)[:BODY_HEAD]}"
    out = []
    for k in kw.keywords:
        for a in k.aliases:
            p = _pattern(a)
            if p.search(title):
                out.append((k.id, a, "title"))
            elif p.search(rest):
                out.append((k.id, a, "body"))
    return out
