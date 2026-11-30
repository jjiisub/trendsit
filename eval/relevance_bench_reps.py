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

class LocalDeferred(Exception):  # noqa: N818 — 오류가 아니라 '나중에 실행'
    """로컬 모델 추론이 필요한데 이번 실행은 캐시만 쓴다(자정 뒤 eval.relevance_bench_local로 채움)."""


class OutsideWindow(Exception):  # noqa: N818
    """로컬 추론 시간 창 밖: 새 묶음을 시작하지 않는다."""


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


def make_reps(kw0: KeywordsConfig, v2: Any, interests: list[Any]) -> list[Rep]:
    names = {k.id: k.canonical for k in kw0.keywords}
    human_q = rv2.criteria_interests(v2)
    kw_human = rv2.keywords_with_aliases(kw0, v2.extra_aliases)
    reps = [
        Rep("human", "(c) 사람이 쓴 정의 + 별칭(keywords.yaml + 보강 별칭)", "이름·정의·별칭 모두 사람",
            human_q, kw_human, None),
        Rep("human_noalias", "사람 정의, 별칭 그물 없음", "이름·정의 사람(별칭 없음)", human_q, None, None),
        Rep("reduced", "사람 정의 + 줄인 별칭(이름 + 한영 표기 1~2개)", "이름·정의 사람, 별칭 2개",
            human_q, _kw_from(kw0, REDUCED_ALIASES), None),
        Rep("oneline", "사람 정의 한 줄(filter.yaml 관심사 문구만, 구분 열·2.1 해석 없음) + 지금 별칭", "이름·정의 한 줄 사람",
            {x.keyword_id: x.text for x in interests}, kw0,
            "\n".join(["| keyword_id | 이름 | 정의 |", "|---|---|---|"]
                      + [f"| `{x.keyword_id}` | {_cell(names[x.keyword_id])} | {_cell(x.text)} |" for x in interests])),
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


# ---------- 표현 × 판정 표 ----------
DAY_ITEMS = 823 / 14  # dev 스냅숏 기간(11/2~11/15) 하루 평균 글 수(github 제외)
WORKERS = 4  # LLM 동시 호출(운영 nightly 추정에 쓰는 값)


def _f(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


@dataclass
class Row:
    rep: str
    judge: str
    dev: dict[str, Any]
    cv: dict[str, float] | None
    calls_dev: int
    gate_frac_full: float | None  # 전체 스냅숏(823건)에서 LLM으로 가는 비율
    sec_item: float  # 글당 계산 시간(초, 직렬)
    nightly_min: float  # 하루치(약 59건) 추가 시간 추정(분), LLM은 WORKERS 동시
    note: str = ""


def rep_section(b: Any, gold: dict[int, bool], llm_names: list[str]) -> tuple[str, list[Row], dict[str, Any]]:
    from trendsit.filter.embed import cosine

    from . import relevance_bench as rb

    ids = [r["id"] for r in b.items]
    gids = [i for i in ids if i in gold]
    allrecs = list(b.snap.values())
    full_texts = {r["id"]: rb.doc_of(r, False, b.flt.doc_chars) for r in allrecs}
    # python -m eval.relevance_bench로 돌면 이 모듈이 보는 relevance_bench는 __main__과 다른 사본이라 꼬리 문구 패턴을 다시 채운다
    rb.PATTERNS[:] = b.v2.strip_patterns
    docs200 = {r["id"]: rb.doc_of(r, True, b.flt.doc_chars) for r in b.items}
    judges = rb.make_judges(llm_names, rb.Ledger()) if llm_names else []
    reps = make_reps(b.kw0, b.v2, b.flt.interests)
    rows: list[Row] = []
    extra: dict[str, Any] = {"reps": reps, "emb": {}, "net": {}, "llm": {}, "status": {}}
    grid2 = None
    llm_cache: dict[tuple[str, str], dict[int, dict[str, Any]]] = {}
    for rep in reps:
        vecs, q = b.embed("full", full_texts, list(rep.queries.values()))
        emb = {i: max(cosine(v, qq) for qq in q) for i, v in vecs.items()}
        emb_sec = b.timings["emb_full"]
        if rep.aliases is not None:
            st = {r["id"]: rb.kw_match(r, rep.aliases, True) for r in allrecs}
        else:
            st = {r["id"]: ("filtered", "no_alias_net") for r in allrecs}
        net = {i: s[0] == "pass" for i, s in st.items()}
        extra["emb"][rep.key], extra["net"][rep.key], extra["status"][rep.key] = emb, net, st

        def frac_gate(t: float, net: dict[int, bool] = net, emb: dict[int, float] = emb) -> float:
            return sum(net[i] or emb[i] >= t for i in emb) / len(emb)

        # 1) 규칙(운영 구조: 그물 통과 + 점수 ≥ a, 그물 밖 + 점수 ≥ c), 두 문턱 교차 검증
        if rep.aliases is not None:
            vals = sorted(emb[i] for i in gids)
            qs = sorted({vals[int(len(vals) * k / 20)] for k in range(20)})
            grid2 = [(a, c) for a in qs for c in qs if c >= a]

            def rule(i: int, g: tuple[float, float], st: dict = st, emb: dict = emb) -> bool:
                return rb.decide_v0(st[i][0], st[i][1], emb[i], g[0], g[1], True)[0]

            def fit_rule(train: list[int], rule: Any = rule, grid: list = grid2) -> Any:
                return rb.tune([(i, gold[i]) for i in train], grid, rule)

            g_all = fit_rule(gids)
            rows.append(Row(rep.key, "규칙(그물 → 임베딩 두 문턱)", metrics([(gold[i], rule(i, g_all)) for i in gids]),
                            rb_cv(gids, gold, fit_rule, lambda i, g, rule=rule: (rule(i, g), 0)), 0, None, emb_sec,
                            DAY_ITEMS * emb_sec / 60, f"문턱 {g_all[0]:.2f}/{g_all[1]:.2f}"))
        # 2) 임베딩 단독
        def fit_e(train: list[int], emb: dict = emb) -> float:
            return single_threshold(train, gold, emb)

        t_e = fit_e(gids)
        rows.append(Row(rep.key, "임베딩 단독", metrics([(gold[i], emb[i] >= t_e) for i in gids]),
                        rb_cv(gids, gold, fit_e, lambda i, t, emb=emb: (emb[i] >= t, 0)), 0, None, emb_sec,
                        DAY_ITEMS * emb_sec / 60, f"문턱 {t_e:.3f}"))
        # 3) 리랭커 단독(사람 정의·이름만·자동 1회차만: 13쌍 × 200건 한 번에 약 10분)
        rr_name = {"human": "crit", "name": "rep_name", "auto1": "rep_auto1"}.get(rep.key)
        rr_from = {"human_noalias": "human", "reduced": "human"}.get(rep.key)
        if rr_name:
            try:
                b.rerank(rr_name, docs200, rep.queries) if rr_name != "crit" else None
            except (LocalDeferred, OutsideWindow):
                rows.append(Row(rep.key, "리랭커 단독", {"precision": None, "recall": None, "f1": None}, None, 0, None,
                                0.0, 0.0, "자정 뒤 실행 대기(eval.relevance_bench_local)"))
                rr_name = None
        if rr_name or rr_from:
            if rr_name:
                rr = b.rerank(rr_name, docs200, rep.queries)
                extra.setdefault("rr", {})[rep.key] = {i: max(s.values()) for i, s in rr.items()}
                extra.setdefault("rr_sec", {})[rep.key] = b.timings[f"rr_{rr_name}_pair"] * len(rep.queries)
            src = rep.key if rr_name else rr_from
            sc, rr_sec = extra["rr"][src], extra["rr_sec"][src]
            if rr_name:
                def fit_r(train: list[int], sc: dict = sc) -> float:
                    return single_threshold(train, gold, sc)

                t_r = fit_r(gids)
                rows.append(Row(rep.key, "리랭커 단독", metrics([(gold[i], sc[i] >= t_r) for i in gids]),
                                rb_cv(gids, gold, fit_r, lambda i, t, sc=sc: (sc[i] >= t, 0)), 0, None, rr_sec,
                                DAY_ITEMS * (rr_sec + emb_sec) / 60, f"문턱 {t_r:.4f}"))
        # 4·5) LLM 전수, 캐스케이드(그물 ∨ 임베딩 ≥ t → LLM)
        table_key = rep.table or "human"
        for j in judges:
            if j.slug == "claude" and rep.key not in ("human", "name", "auto1"):  # Claude는 비교 실험 3벌만
                continue
            ck = (j.slug, table_key)
            if ck not in llm_cache:
                llm_cache[ck] = rb.llm_answers(b, [j], ids, system=lambda s, rep=rep: system_for(s, rep))[j.slug]
            ans = llm_cache[ck]
            extra["llm"][(rep.key, j.slug)] = ans
            keep = {i: ans.get(i, {}).get("label") == "k" for i in ids}
            llm_sec = sum(v.get("sec", 0) for v in ans.values()) / max(len(ans), 1)
            cost_call = sum(v.get("cost", 0) for v in ans.values()) / max(len(ans), 1)
            if rep.key in ("human", "oneline", "name", "auto1", "auto2"):
                rows.append(Row(rep.key, f"LLM 전수({j.model_id})", metrics([(gold[i], keep[i]) for i in gids]), None,
                                len(ids), 1.0, emb_sec + llm_sec,
                                (DAY_ITEMS * llm_sec / WORKERS) / 60, f"건당 ${cost_call:.5f}"))

            def fit_g(train: list[int], net: dict = net, emb: dict = emb) -> float:
                return gate_threshold(train, gold, net, emb)

            def app_g(i: int, t: float, net: dict = net, emb: dict = emb, keep: dict = keep) -> tuple[bool, int]:
                g = net[i] or emb[i] >= t
                return (g and keep[i]), int(g)

            t_g = fit_g(gids)
            fr = frac_gate(t_g)
            calls = sum(app_g(i, t_g)[1] for i in ids)
            rows.append(Row(rep.key, f"캐스케이드: {'그물 ∨ ' if rep.aliases else ''}임베딩 ≥ t → {j.slug}",
                            metrics([(gold[i], app_g(i, t_g)[0]) for i in gids]),
                            rb_cv(gids, gold, fit_g, app_g), calls, fr, emb_sec + fr * llm_sec,
                            (DAY_ITEMS * emb_sec + DAY_ITEMS * fr * llm_sec / WORKERS) / 60,
                            f"t {t_g:.3f}, 하루 LLM 약 {DAY_ITEMS * fr:.0f}건 ${DAY_ITEMS * fr * cost_call:.3f}"))
    return render_rows(rows), rows, extra


def rb_cv(ids: list[int], gold: dict[int, bool], fit: Any, apply: Any) -> dict[str, float]:
    return cv_eval(ids, gold, fit, apply)


def render_rows(rows: list[Row]) -> str:
    L = ["| 표현 | 판정 | 정밀도 | 재현율 | F1 | cv 정밀도 | cv 재현율 | cv F1 | LLM 호출(dev 200) | 전체 스냅숏 LLM 비율 | 글당 초 | 하루 추가 분 | 비고 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        cv = r.cv or {}
        if r.dev.get("precision") is None and r.dev.get("recall") is None:
            L.append(f"| {r.rep} | {r.judge} | - | - | - | - | - | - | - | - | - | - | {r.note} |")
            continue
        L.append(f"| {r.rep} | {r.judge} | {_f(r.dev['precision'])} | {_f(r.dev['recall'])} | {_f(r.dev['f1'])} | "
                 f"{_f(cv.get('precision'))} | {_f(cv.get('recall'))} | {_f(cv.get('f1'))} | {r.calls_dev} | "
                 f"{'-' if r.gate_frac_full is None else f'{r.gate_frac_full:.0%}'} | {r.sec_item:.3f} | {r.nightly_min:.1f} | {r.note} |")
    return "\n".join(L) + "\n"


# ---------- 별칭 분석(질문 3·4), 자동 확장 안정성 ----------
def alias_analysis(b: Any, gold: dict[int, bool], extra: dict[str, Any], cascade_judge: str = "qwen") -> str:
    """운영 별칭(keywords.yaml 그대로, 판정 행 없는 글도 판정)에서 별칭이 통과시킨 글을 사람 정답과 대조한다."""
    from collections import Counter

    from . import relevance_bench as rb

    ids = [r["id"] for r in b.items]
    recs = {r["id"]: r for r in b.items}
    flt = b.flt
    e0 = rb.emb_scores(b, "v0raw", False, [(x.keyword_id, x.text) for x in flt.interests])
    st0 = {i: rb.kw_match(recs[i], b.kw0, False) for i in ids}
    db, ra = flt.drop_below, flt.rescue_above
    keep0 = {i: rb.decide_v0(st0[i][0], st0[i][1], e0[i][0], db, ra)[0] for i in ids}
    only_alias = [i for i in ids if st0[i][0] == "pass" and keep0[i] and e0[i][0] < ra]  # 그물 없으면 못 살아남음
    lost_alias = [i for i in ids if st0[i][0] == "filtered" and (st0[i][1] or "").startswith("excluded:")]
    tp_only = [i for i in only_alias if gold.get(i)]
    fp_only = [i for i in only_alias if i in gold and not gold[i]]
    fn_excl = [i for i in lost_alias if gold.get(i)]
    passed = [i for i in ids if st0[i][0] == "pass" and keep0[i]]
    hit_fp: Counter[str] = Counter()
    hit_tp: Counter[str] = Counter()
    sole_fp: Counter[str] = Counter()
    for i in passed:
        hits = alias_hits(recs[i], b.kw0, [])
        als = {f"{a} ({k})" for k, a, _ in hits}
        (hit_tp if gold.get(i) else hit_fp).update(als)
        if i in gold and not gold[i] and len({k for k, _, _ in hits}) == 1 and len(als) == 1:
            sole_fp.update(als)
    L = ["### 별칭이 하는 일(질문 3, 운영 별칭 그대로 · dev 200건 · 판정 행 없는 글도 판정)", "",
         f"- 별칭 그물을 통과하고 임베딩 0.30 이상이라 keep: {len(passed)}건(정답 k {sum(gold.get(i, False) for i in passed)}, "
         f"d {sum(i in gold and not gold[i] for i in passed)})",
         f"- **별칭 덕에만 통과한 관련 글**(그물 없으면 되살림 문턱 0.50에 못 미침): {len(tp_only)}건",
         f"- **별칭 때문에 통과한 무관 글**(같은 조건의 d): {len(fp_only)}건",
         f"- 제외어 규칙 때문에 떨어진 관련 글: {len(fn_excl)}건(제외어 탈락 {len(lost_alias)}건 중)", "",
         "무관 글을 통과시킨 별칭 상위 10(그 별칭이 걸린 통과 글 중 d 건수 / k 건수, 단독 = 그 별칭 하나로만 걸린 d)", "",
         "| 별칭 (키워드) | d | k | 단독 d |", "|---|---|---|---|"]
    for a, n in hit_fp.most_common(10):
        L.append(f"| {a} | {n} | {hit_tp[a]} | {sole_fp[a]} |")
    return "\n".join(L) + "\n"


def wrong_alias(b: Any, gold: dict[int, bool], extra: dict[str, Any], judge: str = "qwen") -> str:
    """흔한 낱말을 별칭으로 넣었을 때: 운영 구조(그물 → 임베딩 0.30/0.50)와 캐스케이드(그물 ∨ 임베딩 → LLM)의 차이."""
    from . import relevance_bench as rb

    recs_all = b.snap
    ids = [r["id"] for r in b.items]
    flt = b.flt
    e0 = rb.emb_scores(b, "v0raw", False, [(x.keyword_id, x.text) for x in flt.interests])
    hemb = extra["emb"]["human"]
    ans = extra["llm"].get(("human", judge), {})
    keep_llm = {i: ans.get(i, {}).get("label") == "k" for i in ids}
    t_g = gate_threshold(ids, gold, extra["net"]["human"], hemb)
    L = ["### 잘못 넣은 별칭의 영향(질문 4)", "",
         f"운영 구조 = 지금 별칭 + 판정 행 없는 글도 판정(V1a). 캐스케이드 = 사람 정의 + 보강 별칭 그물 ∨ 임베딩 ≥ {t_g:.3f} → {judge}.", "",
         "| 넣은 별칭 | 전체 823건 중 그물 통과가 바뀐 글 | dev: 운영 구조 keep 변화 | dev: 그 중 정답 d | dev: 캐스케이드 LLM 호출 변화 | dev: 캐스케이드 최종 keep 변화 |",
         "|---|---|---|---|---|---|"]
    base_kw = b.kw0
    human_kw = extra["reps"][0].aliases
    for kid, word in WRONG_ALIASES:
        kw_bad = rv2.keywords_with_aliases(base_kw, {kid: [word]})
        hk_bad = rv2.keywords_with_aliases(human_kw, {kid: [word]})
        changed_full = sum(rb.kw_match(r, base_kw, False)[0] != rb.kw_match(r, kw_bad, False)[0] for r in recs_all.values())
        d_keep, d_wrong, d_calls, d_final = 0, 0, 0, 0
        for i in ids:
            r = recs_all[i]
            s0, s1 = rb.kw_match(r, base_kw, False), rb.kw_match(r, kw_bad, False)
            k0 = rb.decide_v0(s0[0], s0[1], e0[i][0], flt.drop_below, flt.rescue_above)[0]
            k1 = rb.decide_v0(s1[0], s1[1], e0[i][0], flt.drop_below, flt.rescue_above)[0]
            if k1 != k0:
                d_keep += 1
                d_wrong += int(k1 and i in gold and not gold[i])
            g0 = extra["net"]["human"][i] or hemb[i] >= t_g
            g1 = rb.kw_match(r, hk_bad, True)[0] == "pass" or hemb[i] >= t_g
            d_calls += int(g1) - int(g0)
            d_final += int((g1 and keep_llm[i]) != (g0 and keep_llm[i]))
        L.append(f"| `{word}` → {kid} | {changed_full} | {d_keep:+d} | {d_wrong} | {d_calls:+d} | {d_final} |")
    return "\n".join(L) + "\n"


def stability(b: Any, gold: dict[int, bool], extra: dict[str, Any], judge: str = "qwen") -> str:
    ids = [r["id"] for r in b.items]
    reps = {r.key: r for r in extra["reps"]}
    if "auto1" not in reps or "auto2" not in reps:
        return ""
    a1, a2 = load_expand(1), load_expand(2)
    jac = []
    for k in a1:
        s1, s2 = {x.lower() for x in a1[k]["aliases"]}, {x.lower() for x in a2[k]["aliases"]}
        jac.append(len(s1 & s2) / len(s1 | s2))
    l1, l2 = extra["llm"].get(("auto1", judge), {}), extra["llm"].get(("auto2", judge), {})
    agree = sum(l1.get(i, {}).get("label") == l2.get(i, {}).get("label") for i in ids) / len(ids)
    n1, n2 = extra["net"]["auto1"], extra["net"]["auto2"]
    agree_net = sum(n1[i] == n2[i] for i in ids) / len(ids)
    lh = extra["llm"].get(("human", judge), {})
    self_rep = sum(lh.get(i, {}).get("label") == l1.get(i, {}).get("label") for i in ids) / len(ids)
    return "\n".join([
        "### 자동 확장의 실행마다 차이(2회 생성)", "",
        f"- 별칭 겹침(키워드별 Jaccard 평균): {sum(jac) / len(jac):.2f} (최소 {min(jac):.2f})",
        f"- 별칭 그물 통과 일치(dev 200건): {agree_net:.1%}",
        f"- {judge} 판정 일치(1회차 정의 vs 2회차 정의, dev 200건): {agree:.1%}",
        f"- 참고: {judge} 판정 일치(사람 정의 vs 1회차 정의): {self_rep:.1%}", ""])
