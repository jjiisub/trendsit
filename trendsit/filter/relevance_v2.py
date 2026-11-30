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
from typing import Any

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


def keywords_with_aliases(kw: KeywordsConfig, extra: dict[str, list[str]], off: Sequence[str] = ()) -> KeywordsConfig:
    """keywords.yaml 별칭에 extra를 덧붙인 사본(원본은 그대로). 없는 keyword_id는 무시하지 않고 오류.

    off: 저장소 기본 키워드인데 kw에 없는 id(관리 화면에서 끈 키워드). 그 보강 별칭은 오류 없이 건너뛴다."""
    ids = {k.id for k in kw.keywords}
    unknown = sorted(set(extra) - ids - set(off))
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


# ---------- 운영 판정(run_filter가 enabled일 때 부른다) ----------
def keyword_status(row: Any, kw: KeywordsConfig, patterns: Sequence[str]) -> tuple[str, str | None]:
    """꼬리 문구를 지운 제목·요약·본문으로 키워드를 다시 맞춘다(저장된 items.filter_status는 바꾸지 않음)."""
    from ..collect.keywords import KeywordMatcher

    m = KeywordMatcher(kw).match(row["title"], strip_boilerplate(row["summary_feed"], patterns),
                                 strip_boilerplate(row["body"], patterns))
    return m.filter_status, m.filter_reason


def judge_defs(cfg: FilterConfig, kw: KeywordsConfig) -> list[Any]:
    from ..core.artifacts_text import KeywordDef

    v2, texts = cfg.relevance_v2, {x.keyword_id: x.text for x in cfg.interests}
    out = []
    for k in kw.keywords:
        d = v2.interests.get(k.id)
        out.append(KeywordDef(id=k.id, name=k.canonical, definition=d.text if d else texts.get(k.id, k.canonical),
                              exclude=d.not_ if d else ""))
    return out


def judge_input(row: Any, defs: list[Any], body_chars: int) -> Any:
    from datetime import datetime, timedelta, timezone

    from ..core.artifacts import Document
    from ..core.artifacts_text import RelevanceJudgeInput

    body = (row["body"] or "").strip() or (row["summary_feed"] or "").strip()
    head = re.sub(r"\s+", " ", body[:body_chars]).strip()
    try:
        day = datetime.fromisoformat(row["published_at"]).astimezone(timezone(timedelta(hours=9))).date().isoformat()
    except (TypeError, ValueError):
        day = row["day"] or ""
    return RelevanceJudgeInput(keywords=defs, title=row["title"] or "", source_name=row["source_id"], date=day,
                               url=row["url"], body=Document(id=f"it:{row['id']}", source=row["source_id"],
                                                              text=head or "(없음)"))


def decide_rows(db: Any, cfg: FilterConfig, rows: list[Any], scores: dict[int, float], keywords: KeywordsConfig | None,
                ctx: Any) -> tuple[dict[int, tuple[str, str]], dict[str, Any]]:
    """{item_id: (decision, reason)}, LLM 판정 요약. judge면 그물을 지난 글만 relevance_judge, 이미 판정한 글은 재사용."""
    from ..core import config as C

    v2 = cfg.relevance_v2
    base_ids = [k.id for k in C.load("keywords.yaml", overlay=False).keywords]  # 관리 화면에서 끈 키워드는 건너뜀
    kw = keywords_with_aliases(keywords or C.load("keywords.yaml"), v2.extra_aliases, off=base_ids)
    db_, ra = thresholds(cfg)
    status = {r["id"]: keyword_status(r, kw, v2.strip_patterns) for r in rows}
    if not v2.judge:
        return {i: decide(s, rs, scores[i], db_, ra, v2.rescue_excluded) for i, (s, rs) in status.items()}, {}
    if ctx is None:
        raise RuntimeError("relevance_v2.judge는 LLM 맥락(ctx)이 필요함: trendsit filter가 만든다")
    from ..core.budget import BudgetExceeded, PriceUnknown
    from ..core.llm import LLMError
    from ..core.role import RoleFailed, load_role, run

    prev = {r["item_id"]: (r["decision"], r["reason"]) for r in db.conn.execute(
        f"SELECT item_id, decision, reason FROM item_relevance WHERE item_id IN ({','.join('?' * len(rows))})",
        [r["id"] for r in rows])} if rows else {}
    role = load_role("relevance_judge", ctx.models)
    defs = judge_defs(cfg, kw)
    out: dict[int, tuple[str, str]] = {}
    info: dict[str, Any] = {"called": 0, "reused": 0, "gated_out": 0, "failed": 0, "cost_usd": 0.0, "stopped": None}
    before = ctx.budget.session_cost
    for r in rows:
        i = r["id"]
        if not (status[i][0] == "pass" or scores[i] >= v2.gate_above):
            out[i] = ("drop", "below_gate")
            info["gated_out"] += 1
            continue
        p = prev.get(i)
        # 같은 글은 다시 묻지 않는다(따라잡기·lookback으로 겹쳐도). 실패·건너뜀(judge_failed/judge_skipped)은 다시 묻는다
        if p and (p[1] == "judge_keep" or (p[1] or "").startswith("judge_drop:")):
            out[i] = p
            info["reused"] += 1
            continue
        if info["stopped"]:
            out[i] = ("keep", "judge_skipped")  # 예산·제공사 오류로 멈춘 뒤: 놓치지 않게 keep, 다음 실행에서 다시 판정
            continue
        try:
            v = run(role, judge_input(r, defs, v2.judge_body_chars), ctx)
            info["called"] += 1
        except RoleFailed as e:
            from ..core.artifacts_text import RelevanceVerdict

            v = RelevanceVerdict.fallback(str(e)[:80], None)  # type: ignore[arg-type]
            info["failed"] += 1
        except (BudgetExceeded, LLMError, PriceUnknown) as e:
            info["stopped"] = f"{type(e).__name__}: {e}"
            out[i] = ("keep", "judge_skipped")
            continue
        if v.label == "keep":
            out[i] = ("keep", "judge_keep" if not v.reason.startswith("대체 출력") else "judge_failed")
        else:
            out[i] = ("drop", "judge_drop:" + (v.drop_types[0] if v.drop_types else "기타"))
    info["cost_usd"] = round(ctx.budget.session_cost - before, 6)
    return out, info
