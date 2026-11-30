"""묶기(같은 사건) 재생 벤치(기획 121 C절): 변형마다 주 전체를 다시 묶고, 표본 쌍이 같은 묶음에 들어가는지를 정답과 맞춘다.

    uv run python -m eval.cluster_bench --labels eval/labels/same_event_v1_dev.consensus.csv          # 기본 변형 표
    uv run python -m eval.cluster_bench --labels eval/labels/same_event_v1_dev.gold.csv --label-col label --variants K0,K5
    uv run python -m eval.cluster_bench fill --decider qwen:decide_event --variants K2a3                # 판정 채우기(LLM)

- 주 재현은 eval.pair_sample과 같다: 현재판 run의 구성원, 저장된 임베딩(새로 계산 안 함), build_pairs. run이 기록한 쌍은
  기록된 sim으로 덮는다(run 뒤 다시 만든 벡터 때문). K0(run의 decide 답 그대로)는 run의 묶음을 그대로 재현해야 한다(검사함)
- 판정 출처: run(그 주 run의 qwen 답), 그리고 <모델>:<역할>(haiku:decide, qwen:decide_event …) 캐시
  (reports/eval/cluster_bench/decide__<모델>_<역할>.jsonl). 캐시에 없는 쌍은 판정 없음(묶지 않음)으로 셈하고 개수를 보인다
- 정답 파일: id(pair_id) + 라벨 열(--label-col, 잠정 정답은 majority, gold는 label). s/d만 채점, 나머지는 뺀다
- DB는 mode=ro. 주 데이터는 --cache-dir에 pickle로 둔다(데이터 폴더 안 씀)
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import fcntl
import hashlib
import json
import os
import pickle
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .relevance_common import ROOT

DATA_ROOT = Path(os.environ.get("TRENDSIT_DATA_ROOT", str(ROOT)))
DECIDE_DIR = ROOT / "reports" / "eval" / "cluster_bench"
CACHE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "trendsit_cluster_bench"
SPEND_FILE = Path.home() / ".config" / "trendsit" / "bench_spend.json"
SPEND_CAP = {"main": 5.0, "temp": 8.0}
LANE = "cluster"
STRATA = ["auto", "judge", "below", "name", "cross", "random"]
# 달러/토큰(claude-api 스킬 가격표 2026-11-03). qwen은 응답 usage.cost를 쓴다
CLAUDE_MODELS = {"haiku": ("claude-haiku-5-5", 0.10e-6, 0.50e-6), "sonnet": ("claude-sonnet-5-5", 2.0e-6, 10.0e-6),
                 "opus": ("claude-opus-5-5", 4.0e-6, 20.0e-6)}


# ---------- 주 데이터 ----------
@dataclass
class WeekData:
    week: str
    run: str
    members: dict[str, Any]
    pairs: list[Any]  # trendsit.brief.cluster.Pair (route는 지금 설정 그대로)
    sims: dict[tuple[str, str], float]
    stored: dict[tuple[str, str], tuple[bool, float | None, str]]  # run이 판정한 쌍 → (same, confidence, reason)
    owner_v0: dict[str, int]
    alias_calls: int
    days: dict[str, str | None] = field(default_factory=dict)  # 구성원 → 날짜(YYYY-MM-DD)
    titles: dict[str, str] = field(default_factory=dict)


def _key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def load_week_data(conn: Any, week: str) -> WeekData:
    from trendsit.brief import aliases as al
    from trendsit.brief import cluster as cl
    from trendsit.brief.evidence import week_evidence
    from trendsit.core import config
    from trendsit.filter.embed import from_blob

    cfg = config.load("brief.yaml")
    model = config.load("filter.yaml").model
    run = conn.execute("SELECT current_run_id FROM weeks WHERE week=?", (week,)).fetchone()["current_run_id"]
    owner = {r["member"]: r["cluster_id"] for r in conn.execute(
        "SELECT ci.member, ci.cluster_id FROM cluster_items ci JOIN clusters c ON c.id=ci.cluster_id WHERE c.run_id=?",
        (run,))}
    ev = week_evidence(SimpleNamespace(conn=conn), week)
    members = {k: m for k, m in ev.members.items() if k in owner}
    vecs = {}
    for k, m in members.items():
        if m.channel == "text":
            r = conn.execute("SELECT vec FROM item_embeddings WHERE model=? AND item_id=?", (model, m.item_id)).fetchone()
        else:
            r = conn.execute("SELECT vec FROM member_embeddings WHERE model=? AND member=?", (model, k)).fetchone()
        vecs[k] = from_blob(r["vec"])
    table = al.decided_table(SimpleNamespace(conn=conn), list(members.values()), cfg)
    pairs, sims = cl.build_pairs(members, vecs, table, cfg)
    stored, rows = {}, {}
    for r in conn.execute("SELECT a, b, sim, decided, answer, confidence, reason FROM cluster_pairs WHERE run_id=?", (run,)):
        rows[_key(r["a"], r["b"])] = r
        if r["decided"] and r["answer"] is not None:
            stored[_key(r["a"], r["b"])] = (bool(r["answer"]), r["confidence"], r["reason"] or "")
    for p in pairs:
        r = rows.get(_key(p.a, p.b))
        if r is not None:
            p.sim = r["sim"]
            sims[(p.a, p.b)] = sims[(p.b, p.a)] = r["sim"]
    n_dec = sum(1 for p in pairs if p.route == "decide")
    alias_calls = max(0, cfg.cluster.decide.max_calls_per_week - len(stored)) if n_dec > len(stored) else 0
    days = {k: (m.source or {}).get("date") for k, m in members.items()}
    titles = {k: m.title for k, m in members.items()}
    return WeekData(week, run, members, pairs, sims, stored, owner, alias_calls, days, titles)


def load_weeks(db: Path, weeks: list[str], cache_dir: Path = CACHE_DIR, log: Callable[[str], None] = print
               ) -> dict[str, WeekData]:
    from .pair_sample import connect_ro

    out = {}
    conn = None
    cache_dir.mkdir(parents=True, exist_ok=True)
    for wk in weeks:
        conn = conn or connect_ro(db)
        run = conn.execute("SELECT current_run_id FROM weeks WHERE week=?", (wk,)).fetchone()["current_run_id"]
        path = cache_dir / f"{wk}__{run}.pkl"
        if path.exists():
            out[wk] = WeekData(**pickle.loads(path.read_bytes()))  # 필드 dict로 저장(실행 방식과 무관하게 읽힘)
            continue
        log(f"{wk}: 주 재현 중(run {run})")
        out[wk] = load_week_data(conn, wk)
        path.write_bytes(pickle.dumps(dict(vars(out[wk]))))
    if conn is not None:
        conn.close()
    return out


# ---------- 쌍 특징(K2·K4) ----------
def _stem(name: str) -> str:
    import re

    from trendsit.brief.aliases import SIZE_WORDS

    words = [w for w in re.findall(r"[a-z가-힣]+", name.lower()) if w not in SIZE_WORDS and w not in {"v", "x"}]
    return "".join(words)


def name_conflict(a_names: set[str], b_names: set[str]) -> list[str]:
    """같은 계열(숫자·크기를 뺀 줄기가 같음)의 서로 다른 버전 이름을 한쪽씩만 가지면 충돌(112 8.5 Q2).
    그 줄기의 같은 이름을 양쪽이 함께 가지면(비교 대상으로 같이 언급) 충돌로 보지 않는다."""
    from trendsit.brief.aliases import differs_in_version

    shared_stems = {_stem(n) for n in a_names & b_names}
    out = []
    for x in sorted(a_names - b_names):
        sx = _stem(x)
        if len(sx) < 3 or sx in shared_stems:
            continue
        for y in sorted(b_names - a_names):
            if _stem(y) == sx and differs_in_version(x, y):
                out.append(f"{x}≠{y}")
    return out


def day_gap(wd: WeekData, a: str, b: str) -> int | None:
    da, db_ = wd.days.get(a), wd.days.get(b)
    if not da or not db_:
        return None
    return abs((date.fromisoformat(da[:10]) - date.fromisoformat(db_[:10])).days)


def title_ratio(wd: WeekData, a: str, b: str) -> float:
    from rapidfuzz import fuzz

    return fuzz.token_sort_ratio(wd.titles.get(a) or "", wd.titles.get(b) or "")


# ---------- 변형 ----------
@dataclass(frozen=True)
class Variant:
    name: str
    decider: str = "run"  # run / <모델>:<역할>
    decider_auto: str | None = None  # auto 구간에서 decide로 보낸 쌍(via=auto)만 다른 판정 출처로
    border_event: str = "none"  # border 쌍(via=border)도 decider_auto로: none / same_source / same_form(교차 제외) / all
    event_name: bool = False  # 이름 공유 경로(via=name) 쌍에도 border_event 규칙
    cap: int | None = 60  # 주당 decide 상한(별칭 decide 몫을 뺀다). None = 상한 없음
    order: str = "sim"  # sim / name_first / near_date
    routing: str = "v0"  # v0 / k2(이름 충돌 분리 + 날짜 조건 + 이름 공유 경로 넓힘)
    k2_days: int = 3
    k2_name_border: float = 0.55
    k2_border_need: str = "date_or_name"  # border 구간(이름 공유 없음) decide 조건: any / date_or_name / name
    k2_conflict: str = "block"  # block: 충돌 쌍은 auto·decide 안 함 / decide: auto를 decide로 / off
    auto: float | None = None  # 자동 병합 문턱 덮기(구성은 운영 brief.yaml 값이 기본)
    border: float | None = None
    min_conf: float | None = None
    cannot_conf: float | None = None  # cannot-link 확신 문턱(None = min_conf)
    auto_route: str = "auto"  # auto(v0) / same_source(같은 매체 쌍은 auto 대신 decide) / all(auto 구간 전부 decide)
    near_dup: float = 1.01  # auto_route가 바꿔도 이 유사도 이상은 자동 병합으로 둔다
    republish: bool = False  # K4: 제목이 거의 같은 같은 채널 쌍은 선제 병합
    republish_ratio: float = 92.0
    note: str = ""


VARIANTS: dict[str, Variant] = {v.name: v for v in [
    Variant("K0", note="기준선: 지금 설정 + run의 qwen 판정(주 60 상한, 유사도 순)"),
    Variant("K0_haiku", decider="haiku:decide", note="K0 구조 그대로, 판정만 Claude Haiku(같은 지시문). K1·K3 비교 기준"),
    Variant("K1_haiku", decider="haiku:decide", cap=None, note="K1 상한 풀기: decide 후보 전부 판정"),
    Variant("K1n_haiku", decider="haiku:decide", order="name_first",
            note="K1 우선순위만: 상한 60 그대로, 구체 이름 공유 쌍을 먼저"),
    Variant("K2_haiku", decider="haiku:decide", cap=None, routing="k2",
            note="K2 특징 결합: 이름 충돌 분리, border 구간은 날짜 3일 안 또는 이름 공유만 decide"),
    Variant("K3_haiku", decider="haiku:decide_event", cap=None, note="K3 지시문 교체(기준 문서) + 상한 풀기"),
    Variant("K3c_haiku", decider="haiku:decide_event", note="K3 지시문 교체만(상한 60)"),
    Variant("K23_haiku", decider="haiku:decide_event", cap=None, routing="k2", note="K2 + K3"),
    Variant("K2s_haiku", decider="haiku:decide", cap=None, auto_route="same_source",
            note="K2 매체 특징: 같은 매체 쌍은 자동 병합 대신 decide(상한 없음)"),
    Variant("K2s3_haiku", decider="haiku:decide_event", cap=None, auto_route="same_source",
            note="K2 매체 특징 + K3 지시문(상한 없음)"),
    Variant("K2a3_haiku", decider="haiku:decide_event", cap=None, auto_route="all",
            note="auto 구간도 전부 decide + K3 지시문(상한 없음)"),
    Variant("K2s3c_haiku", decider="haiku:decide_event", auto_route="same_source",
            note="K2 매체 특징 + K3 지시문, 상한 60 그대로"),
    Variant("K1", decider="qwen:decide", cap=None, note="K1 상한 풀기(운영 qwen 확인)"),
    Variant("K3", decider="qwen:decide_event", cap=None, note="K3 지시문 교체 + 상한 풀기(운영 qwen 확인)"),
    Variant("K2s", decider="qwen:decide", cap=None, auto_route="same_source", note="K2 매체 특징(운영 qwen 확인)"),
    Variant("K2a3", decider="qwen:decide_event", cap=None, auto_route="all",
            note="auto 구간도 decide + 모든 쌍 K3 지시문(운영 qwen 확인)"),
    Variant("K5", decider="qwen:decide", decider_auto="qwen:decide_event", cap=None, auto_route="all",
            note="권고: auto 구간도 decide(같은 사건 지시문), 나머지는 기존 지시문, 상한 없음. 운영 qwen"),
    Variant("K5_haiku", decider="haiku:decide", decider_auto="haiku:decide_event", cap=None, auto_route="all",
            note="K5 구조를 Claude Haiku 판정으로"),
    Variant("K5k2", decider="qwen:decide", decider_auto="qwen:decide_event", cap=None, auto_route="all",
            routing="k2", note="K5 + K2 이름 충돌·날짜 조건(호출 7% 감소)"),
    Variant("K6", decider="qwen:decide", decider_auto="qwen:decide_event", cap=300, auto_route="all",
            border_event="same_source", note="K5 + border 구간 같은 매체 쌍도 같은 사건 지시문"),
    Variant("K7", decider="qwen:decide", decider_auto="qwen:decide_event", cap=300, auto_route="all",
            border_event="same_form", note="K5 + border 구간에서 교차(채널·언어가 다른) 쌍만 기존 지시문"),
    Variant("K7all", decider="qwen:decide", decider_auto="qwen:decide_event", cap=300, auto_route="all",
            border_event="all", note="K5 + border 구간 전부 같은 사건 지시문"),
    Variant("K6n", decider="qwen:decide", decider_auto="qwen:decide_event", cap=300, auto_route="all",
            border_event="same_source", event_name=True, note="K6 + 이름 공유 경로도"),
    Variant("K7n", decider="qwen:decide", decider_auto="qwen:decide_event", cap=300, auto_route="all",
            border_event="same_form", event_name=True, note="K7 + 이름 공유 경로도"),
    Variant("K7n_v2", decider="qwen:decide", decider_auto="qwen:decide_event_v2", cap=300, auto_route="all",
            border_event="same_form", event_name=True, note="최종 권고(후속 2): K7n + 지시문 v2"),
    Variant("K4", republish=True, note="K4 재게재 근접 중복 선제 병합 + 기준선"),
]}


def parse_variant(spec: str) -> Variant:
    """이름(VARIANTS) 또는 이름+키=값+키=값(예: K1_haiku+cap=120+order=name_first). 변형 목록은 쉼표로 나눈다."""
    base, _, rest = spec.partition("+")
    v = VARIANTS[base]
    if not rest:
        return v
    kw: dict[str, Any] = {}
    types = {f.name: f.type for f in dataclasses.fields(Variant)}
    for part in rest.split("+"):
        k, _, val = part.partition("=")
        t = str(types[k])
        if val in ("None", "none"):
            kw[k] = None
        elif "bool" in t:
            kw[k] = val.lower() in ("1", "true", "yes")
        elif "int" in t:
            kw[k] = int(val)
        elif "float" in t:
            kw[k] = float(val)
        else:
            kw[k] = val
    return dataclasses.replace(v, name=spec, **kw)


def route_pairs(wd: WeekData, v: Variant, cfg: Any) -> list[Any]:
    """변형의 경로(auto/decide/none)를 매긴 Pair 사본. 기본 경로는 운영 코드 assign_route(변형 설정 반영),
    그 위에 K2 특징(이름 충돌·날짜)을 얹는다."""
    from trendsit.brief.cluster import assign_route

    c = variant_cfg(cfg, v)
    if v.routing == "k2":
        c = c.model_copy(update={"cluster": c.cluster.model_copy(update={"name_border": v.k2_name_border})})
    out = []
    for p0 in wd.pairs:
        p = dataclasses.replace(p0)
        ma, mb = wd.members[p.a], wd.members[p.b]
        assign_route(p, ma, mb, c)
        if v.routing == "k2" and p.route != "none":
            conf = name_conflict(set(_names(wd, p.a)), set(_names(wd, p.b)))
            if conf and v.k2_conflict == "block":
                p.route, p.via = "none", "conflict"
            elif conf and v.k2_conflict == "decide" and p.route == "auto":
                p.route, p.via = "decide", "conflict"
            elif p.route == "decide" and p.via == "border" and not p.specific_names:
                gap = day_gap(wd, p.a, p.b)
                near = gap is not None and gap <= v.k2_days
                if v.k2_border_need == "name" or (v.k2_border_need == "date_or_name" and not near):
                    p.route, p.via = "none", "k2_cut"
        out.append(p)
    return out


_NAME_CACHE: dict[tuple[str, str], frozenset[str]] = {}


def _names(wd: WeekData, k: str) -> frozenset[str]:
    """구성원의 이름 열쇠(별칭 정본 반영 전, norm_key). 충돌 판정용."""
    from trendsit.brief.aliases import norm_key

    key = (wd.week, k)
    if key not in _NAME_CACHE:
        _NAME_CACHE[key] = frozenset(norm_key(n) for n in wd.members[k].entities if n.strip())
    return _NAME_CACHE[key]


def decide_order(todo: list[Any], v: Variant, wd: WeekData) -> list[Any]:
    if v.order == "sim":
        return sorted(todo, key=lambda p: -p.sim)
    if v.order == "name_first":
        return sorted(todo, key=lambda p: (not p.specific_names, -p.sim))
    if v.order == "near_date":
        return sorted(todo, key=lambda p: (not p.specific_names, (day_gap(wd, p.a, p.b) or 9) > v.k2_days, -p.sim))
    raise ValueError(v.order)


# ---------- 판정 캐시 ----------
def decider_path(decider: str, root: Path = DECIDE_DIR) -> Path:
    model, _, role = decider.partition(":")
    return root / f"decide__{model}_{role}.jsonl"


_LOCK = threading.Lock()


def load_answers(decider: str, root: Path = DECIDE_DIR) -> dict[tuple[str, str, str], dict[str, Any]]:
    path = decider_path(decider, root)
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("ok"):
                    out[(r["week"], *_key(r["a"], r["b"]))] = r
    return out


def append_answer(decider: str, rec: dict[str, Any], root: Path = DECIDE_DIR) -> None:
    path = decider_path(decider, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ---------- 한 주 묶기 ----------
def use_auto_decider(p: Any, v: Variant, wd: WeekData) -> bool:
    """이 쌍을 decider_auto(같은 사건 지시문)로 판정하나. 운영 코드 trendsit.brief.cluster.uses_auto_role과 같은 규칙."""
    from trendsit.brief.cluster import uses_auto_role

    return uses_auto_role(p, wd.members[p.a], wd.members[p.b], v.border_event, v.event_name)


def variant_cfg(cfg: Any, v: Variant) -> Any:
    """변형의 문턱·확신 덮기를 반영한 BriefConfig 사본(agglomerate가 읽는 값)."""
    cl_ = cfg.cluster
    dec = cl_.decide.model_copy(update={
        "min_confidence": v.min_conf if v.min_conf is not None else cl_.decide.min_confidence,
        "cannot_min_confidence": v.cannot_conf if v.cannot_conf is not None else cl_.decide.cannot_min_confidence})
    th = cl_.thresholds.model_copy(update={"auto": v.auto if v.auto is not None else cl_.thresholds.auto,
                                           "border": v.border if v.border is not None else cl_.thresholds.border})
    upd: dict[str, Any] = {"decide": dec, "thresholds": th, "auto_route": v.auto_route if v.auto_route != "auto"
                           else cl_.auto_route, "near_dup": v.near_dup if v.near_dup <= 1.0 else cl_.near_dup}
    return cfg.model_copy(update={"cluster": cl_.model_copy(update=upd)})


@dataclass
class WeekRun:
    owner: dict[str, int]
    pairs: dict[tuple[str, str], Any]
    candidates: int
    decided: int
    missing: int
    capped: int
    forced: int
    blocked: int


def run_week(wd: WeekData, v: Variant, cfg: Any, answers: dict[tuple[str, str, str], dict[str, Any]] | None,
             answers_auto: dict[tuple[str, str, str], dict[str, Any]] | None = None) -> WeekRun:
    from trendsit.brief import cluster as cl

    pairs = route_pairs(wd, v, cfg)
    todo = decide_order([p for p in pairs if p.route == "decide"], v, wd)
    cap = None if v.cap is None else max(0, v.cap - wd.alias_calls)
    take = todo if cap is None else todo[:cap]
    missing = 0
    for p in take:
        k = _key(p.a, p.b)
        if v.decider == "run":
            ans = wd.stored.get(k)
            if ans is None:
                missing += 1
                continue
            p.decided, p.same, p.confidence, p.reason = True, ans[0], ans[1], ans[2]
        else:
            src = answers_auto if (answers_auto is not None and use_auto_decider(p, v, wd)) else answers
            r = (src or {}).get((wd.week, *k))
            if r is None:
                missing += 1
                continue
            p.decided, p.same, p.confidence, p.reason = True, r["same"], r["confidence"], r.get("reason", "")
    forced = 0
    if v.republish:
        for p in pairs:
            ma, mb = wd.members[p.a], wd.members[p.b]
            if ma.channel == mb.channel == "text" and not p.decided and p.sim >= cfg.cluster.thresholds.border \
                    and title_ratio(wd, p.a, p.b) >= v.republish_ratio:
                p.decided, p.same, p.confidence, p.reason, p.via = True, True, 1.0, "재게재(제목 거의 같음)", "republish"
                forced += 1
    c = variant_cfg(cfg, v)
    clusters, blocked = cl.agglomerate(wd.members, pairs, wd.sims, c)
    owner = {k: i for i, cc_ in enumerate(clusters) for k in cc_.members}
    return WeekRun(owner, {_key(p.a, p.b): p for p in pairs if p.route != "none" or p.decided or p.via},
                   len(todo), sum(p.decided for p in take), missing, len(todo) - len(take), forced, len(blocked))


# ---------- 채점 ----------
def load_labels(path: Path, col: str) -> dict[str, str]:
    out = {}
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            lab = (r.get(col) or "").strip().lower()
            pid = r.get("id") or r.get("pair_id")
            if pid and lab in ("s", "d"):
                out[pid] = lab
    return out


def load_snapshot(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def prf(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return p, r, f


def why(p: Any | None, same_pred: bool, min_conf: float = 0.6) -> str:
    """오답 원인 분류. 같은 묶음인데 그 쌍 자체는 연결이 아니면 전이 병합(다른 구성원 경유)."""
    direct = p is not None and (p.route == "auto" or (p.decided and p.same and (p.confidence or 0) >= min_conf))
    if same_pred:
        if not direct:
            return "전이 병합(다른 구성원 경유)"
        return "자동 병합" if p.route == "auto" and not p.decided else "판정 같다"
    if p is None or (p.route == "none" and not p.decided):
        return f"경로 없음({p.via})" if p is not None and p.via else "경로 없음(문턱 아래)"
    if direct:
        return "연결됐는데 합치기 막힘(평균 연결·cannot-link·교차·크기)"
    if not p.decided:
        return "판정 대상인데 상한으로 판정 없음"
    return "판정 다르다/낮은 확신"


def strata_weights(meta_path: Path) -> dict[str, float]:
    """층 가중(참고): 층 자격 쌍 수 / 뽑은 쌍 수. 층 자격이 겹치고(한 쌍이 여러 층 자격) 랜덤 층은 전체 쌍이라 거친 추정이다."""
    if not meta_path.exists():
        return {}
    m = json.loads(meta_path.read_text(encoding="utf-8"))
    return {k: m["eligible"][k] / q for k, q in m["quotas"].items() if q}


def weighted_prf(rows: list[dict[str, Any]], w: dict[str, float]) -> tuple[float | None, float | None, float | None]:
    c = Counter()
    for r in rows:
        k = ("tp" if r["gold"] else "fp") if r["pred"] else ("fn" if r["gold"] else "tn")
        c[k] += w.get(r["stratum"], 1.0)
    return prf(c["tp"], c["fp"], c["fn"])


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return round(c - h, 3), round(c + h, 3)


def score(sample: list[dict[str, Any]], labels: dict[str, str], runs: dict[str, WeekRun]) -> dict[str, Any]:
    rows = []
    for s in sample:
        lab = labels.get(s["pair_id"])
        if lab is None:
            continue
        wr = runs[s["week"]]
        a, b = s["a"]["id"], s["b"]["id"]
        pred = wr.owner.get(a) == wr.owner.get(b)
        rows.append({"pair_id": s["pair_id"], "stratum": s["stratum"], "gold": lab == "s", "pred": pred,
                     "why": why(wr.pairs.get(_key(a, b)), pred), "sim": s["sim"]})
    tot = Counter()
    by: dict[str, Counter] = {k: Counter() for k in STRATA}
    errors = Counter()
    for r in rows:
        k = ("tp" if r["gold"] else "fp") if r["pred"] else ("fn" if r["gold"] else "tn")
        tot[k] += 1
        by[r["stratum"]][k] += 1
        if k in ("fp", "fn"):
            errors[(k, r["why"])] += 1
    return {"n": len(rows), "counts": tot, "by": by, "prf": prf(tot["tp"], tot["fp"], tot["fn"]), "errors": errors,
            "rows": rows}


def snapshot_check(sample: list[dict[str, Any]], runs: dict[str, WeekRun]) -> int:
    """K0 재현 검사: 스냅숏 cluster_same_v0와 다른 쌍 수(0이어야 함)."""
    bad = 0
    for s in sample:
        wr = runs[s["week"]]
        bad += (wr.owner.get(s["a"]["id"]) == wr.owner.get(s["b"]["id"])) != s["cluster_same_v0"]
    return bad


# ---------- LLM 판정 채우기 ----------
def role_messages(role_name: str, inp: Any) -> tuple[str, str, Any]:
    from trendsit.core import config
    from trendsit.core.render import render_data
    from trendsit.core.role import load_role

    role = load_role(role_name, config.load("models.yaml"))
    return role.system_prompt, f"{render_data(inp)}\n\n{role.instructions()}", role


def _spend_add(key: str, usd: float) -> dict[str, Any]:
    SPEND_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(SPEND_FILE, "a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        raw = f.read()
        d = json.loads(raw) if raw.strip() else {"main_usd": 0.0, "temp_usd": 0.0, "by_lane": {}}
        d[f"{key}_usd"] = round(d.get(f"{key}_usd", 0.0) + usd, 6)
        lane = d.setdefault("by_lane", {}).get(LANE)
        lane = lane if isinstance(lane, dict) else {"main_usd": float(lane or 0.0)}  # 다른 레인과 같은 형식
        lane[f"{key}_usd"] = round(lane.get(f"{key}_usd", 0.0) + usd, 6)
        d["by_lane"][LANE] = lane
        f.seek(0)
        f.truncate()
        f.write(json.dumps(d, ensure_ascii=False, indent=1))
        fcntl.flock(f, fcntl.LOCK_UN)
    return d


def _spend_read() -> dict[str, Any]:
    if not SPEND_FILE.exists():
        return {"main_usd": 0.0, "temp_usd": 0.0, "by_lane": {}}
    with open(SPEND_FILE, encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        raw = f.read()
        fcntl.flock(f, fcntl.LOCK_UN)
    return json.loads(raw) if raw.strip() else {"main_usd": 0.0, "temp_usd": 0.0, "by_lane": {}}


class SpendCap(Exception):
    pass


def pick_key(d: dict[str, Any]) -> str | None:
    """장부 policy를 따른 키: weighted면 (since 이후 사용액 / 가중치)가 작은 키, 상한에 닿은 키는 뺀다.
    policy가 없으면 주 키를 먼저 쓰고 상한이면 임시 키(121 0장 원안). 둘 다 상한이면 None."""
    pol = d.get("policy") or {}
    caps = pol.get("caps") or SPEND_CAP
    open_ = [k for k in ("main", "temp") if d.get(f"{k}_usd", 0.0) < caps.get(k, SPEND_CAP[k])]
    if not open_:
        return None
    if pol.get("mode") != "weighted":
        return open_[0]
    w, since = pol.get("weights") or {}, pol.get("since") or {}
    used = {k: d.get(f"{k}_usd", 0.0) - since.get(f"{k}_usd", 0.0) for k in open_}
    return min(open_, key=lambda k: (used[k] / max(w.get(k, 1), 1e-9), k != "temp"))


def make_caller(decider: str) -> Callable[[str, str], tuple[dict[str, Any], float, int, int]]:
    """(system, user) → (답 dict, 비용, 입력 토큰, 출력 토큰). 키 값은 다루기만 하고 남기지 않는다."""
    from trendsit.core.artifacts_brief import DecideAnswer
    from trendsit.core.llm import strict_json_schema

    from . import llm_clients as lc

    model, _, _role = decider.partition(":")
    schema = strict_json_schema(DecideAnswer)
    if model in CLAUDE_MODELS:
        mid, pin, pout = CLAUDE_MODELS[model]
        client = lc.AnthropicClient(mid, effort="low", max_tokens=4000, log=lambda s: print(s, file=sys.stderr))

        def call(system: str, user: str) -> tuple[dict[str, Any], float, int, int]:
            rep = client.call(system, user, schema)
            ans = DecideAnswer.model_validate_json(rep.text)
            return ans.model_dump(), rep.tokens_in * pin + rep.tokens_out * pout, rep.tokens_in, rep.tokens_out
        return call
    if model == "qwen":
        from trendsit.core import config
        from trendsit.core.config import get_secret

        spec = config.load("models.yaml").models["generate"]
        state = {"key": "main"}

        class Qwen(lc.OpenRouterClient):
            def body(self, system: str, user: str, schema_: dict[str, Any]) -> dict[str, Any]:
                b = super().body(system, user, schema_)
                b["max_tokens"] = 300
                b["reasoning"] = {"enabled": False}
                b["response_format"]["json_schema"]["name"] = "DecideAnswer"
                if spec.provider is not None:
                    b["provider"] = spec.provider.model_dump(exclude_none=True)
                return b

        def key() -> str | None:
            return get_secret("OPENROUTER_API_KEY" if state["key"] == "main" else "OPENROUTER_API_KEY_TEMP")

        client = Qwen(spec.id, temperature=0.0, api_key=key)

        def call(system: str, user: str) -> tuple[dict[str, Any], float, int, int]:
            with _LOCK:  # 키 고르기와 호출 전 상한 확인(장부 policy)
                state["key"] = pick_key(_spend_read())
            if state["key"] is None:
                raise SpendCap("OpenRouter 상한 도달(장부 policy.caps)")
            try:
                rep = client.call(system, user, schema)
            except lc.ClientError as e:
                if e.cost_usd:
                    _spend_add(state["key"], e.cost_usd)
                raise
            _spend_add(state["key"], rep.cost_usd)
            ans = DecideAnswer.model_validate_json(rep.text)
            return ans.model_dump(), rep.cost_usd, rep.tokens_in, rep.tokens_out
        return call
    raise ValueError(f"모르는 판정 모델: {model}")


def needed_pairs(weeks: dict[str, WeekData], variants: list[Variant], cfg: Any) -> dict[str, list[Any]]:
    """변형들이 판정할 쌍(주별, 상한 안). 같은 판정 출처의 변형만 넘긴다."""
    out: dict[str, dict[tuple[str, str], Any]] = {wk: {} for wk in weeks}
    for v in variants:
        for wk, wd in weeks.items():
            pairs = route_pairs(wd, v, cfg)
            todo = decide_order([p for p in pairs if p.route == "decide"], v, wd)
            cap = None if v.cap is None else max(0, v.cap - wd.alias_calls)
            for p in (todo if cap is None else todo[:cap]):
                out[wk][_key(p.a, p.b)] = p
    return {wk: list(d.values()) for wk, d in out.items()}


def fill(weeks: dict[str, WeekData], decider: str, variants: list[Variant], cfg: Any, workers: int = 8,
         limit: int | None = None, root: Path = DECIDE_DIR, log: Callable[[str], None] = print) -> dict[str, Any]:
    from trendsit.brief import cluster as cl

    model, _, role_name = decider.partition(":")
    have = load_answers(decider, root)
    need = needed_pairs(weeks, variants, cfg)
    todo = [(wk, p) for wk, ps in need.items() for p in sorted(ps, key=lambda p: -p.sim)
            if (wk, *_key(p.a, p.b)) not in have]
    if limit is not None:
        todo = todo[:limit]
    log(f"{decider}: 필요 {sum(len(v) for v in need.values())}쌍, 캐시 {len(have)}, 부를 것 {len(todo)}")
    call = make_caller(decider)
    stats = Counter()
    cost = [0.0]
    stop = threading.Event()

    def one(item: tuple[str, Any]) -> None:
        if stop.is_set():
            return
        wk, p = item
        wd = weeks[wk]
        inp = cl.decide_input(p, wd.members, with_date=role_name.startswith("decide_event"))
        system, user, role = role_messages(role_name, inp)
        t0 = time.time()
        rec = {"week": wk, "a": min(p.a, p.b), "b": max(p.a, p.b), "sim": p.sim, "decider": decider,
               "prompt_hash": role.prompt_hash, "input_hash": hashlib.sha256(user.encode()).hexdigest()[:12]}
        for attempt in range(4):
            try:
                ans, usd, tin, tout = call(system, user)
                rec |= {"ok": True, "same": ans["same"], "confidence": ans["confidence"], "reason": ans["reason"],
                        "cost_usd": round(usd, 6), "tokens_in": tin, "tokens_out": tout,
                        "sec": round(time.time() - t0, 2), "attempts": attempt + 1}
                break
            except SpendCap as e:
                stop.set()
                rec |= {"ok": False, "error": str(e)}
                break
            except Exception as e:  # noqa: BLE001  (재시도 후 기록)
                rec |= {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
                if getattr(e, "kind", "retry") == "fatal" and "Validation" not in type(e).__name__:
                    break
                time.sleep(min(30, 3 * 2 ** attempt))
        append_answer(decider, rec, root)
        with _LOCK:
            stats["ok" if rec.get("ok") else "fail"] += 1
            cost[0] += rec.get("cost_usd", 0.0)
            n = stats["ok"] + stats["fail"]
            if n % 50 == 0:
                log(f"  {n}/{len(todo)} 완료, 실패 {stats['fail']}, ${cost[0]:.3f}")

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo))
    log(f"{decider}: 성공 {stats['ok']}, 실패 {stats['fail']}, 비용 ${cost[0]:.4f}" + (" (상한으로 멈춤)" if stop.is_set() else ""))
    return {"ok": stats["ok"], "fail": stats["fail"], "cost": cost[0], "stopped": stop.is_set()}


# ---------- 표 ----------
def fmt(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


def decider_stats(decider: str, root: Path = DECIDE_DIR) -> dict[str, float]:
    if decider == "run":
        return {}
    rs = list(load_answers(decider, root).values())
    if not rs:
        return {}
    return {"usd": sum(r.get("cost_usd", 0) for r in rs) / len(rs), "sec": sum(r.get("sec", 0) for r in rs) / len(rs),
            "same_rate": sum(r["same"] for r in rs) / len(rs)}


def evaluate(weeks: dict[str, WeekData], sample: list[dict[str, Any]], labels: dict[str, str],
             variants: list[Variant], cfg: Any, root: Path = DECIDE_DIR,
             weights: dict[str, float] | None = None) -> list[dict[str, Any]]:
    out = []
    for v in variants:
        answers = load_answers(v.decider, root) if v.decider != "run" else None
        aa = load_answers(v.decider_auto, root) if v.decider_auto else None
        runs = {wk: run_week(wd, v, cfg, answers, aa) for wk, wd in weeks.items()}
        sc = score(sample, labels, runs)
        if weights:
            sc["weighted"] = weighted_prf(sc["rows"], weights)
        st = decider_stats(v.decider, root)
        calls = {wk: r.decided + r.missing for wk, r in runs.items()}
        out.append({"variant": v, "score": sc, "runs": runs, "calls_per_week": calls, "stats": st,
                    "check": snapshot_check(sample, runs) if v.name == "K0" else None})
    return out


def ci(x: tuple[float, float] | None) -> str:
    return "-" if x is None else f"{x[0]:.2f}~{x[1]:.2f}"


def table(results: list[dict[str, Any]]) -> str:
    head = ("| 변형 | P | R | F1 | TP/FP/FN/TN | P 95% | R 95% | 가중 P/R(참고) | decide 후보(주) | 호출(주) | 판정 없음 | 상한 밖 | 비고 |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    lines = [head]
    for r in results:
        v, sc = r["variant"], r["score"]
        p, rc, f = sc["prf"]
        c = sc["counts"]
        runs = r["runs"]
        cand = "/".join(str(x.candidates) for x in runs.values())
        calls = "/".join(str(r["calls_per_week"][wk]) for wk in runs)
        miss = sum(x.missing for x in runs.values())
        capped = "/".join(str(x.capped) for x in runs.values())
        wp, wr_, _ = sc.get("weighted", (None, None, None))
        pi, ri = wilson(c["tp"], c["tp"] + c["fp"]), wilson(c["tp"], c["tp"] + c["fn"])
        lines.append(f"| {v.name} | {fmt(p)} | {fmt(rc)} | {fmt(f)} | {c['tp']}/{c['fp']}/{c['fn']}/{c['tn']} | {ci(pi)} | "
                     f"{ci(ri)} | {fmt(wp)}/{fmt(wr_)} | {cand} | "
                     f"{calls} | {miss} | {capped} | {v.note} |")
    return "\n".join(lines)


def strata_table(results: list[dict[str, Any]]) -> str:
    lines = ["| 변형 | " + " | ".join(STRATA) + " |", "|---|" + "---|" * len(STRATA)]
    for r in results:
        cells = []
        for s in STRATA:
            c = r["score"]["by"][s]
            p, rc, _ = prf(c["tp"], c["fp"], c["fn"])
            cells.append(f"P {fmt(p)} R {fmt(rc)} ({c['tp']}/{c['fp']}/{c['fn']}/{c['tn']})")
        lines.append(f"| {r['variant'].name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def errors_table(results: list[dict[str, Any]]) -> str:
    lines = ["| 변형 | 오답(종류: 원인 쌍 수) |", "|---|---|"]
    for r in results:
        e = r["score"]["errors"]
        txt = "; ".join(f"{k.upper()} {w} {n}" for (k, w), n in sorted(e.items(), key=lambda x: (x[0][0], -x[1])))
        lines.append(f"| {r['variant'].name} | {txt or '없음'} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="묶기 재생 벤치")
    ap.add_argument("cmd", nargs="?", default="score", choices=["score", "fill"])
    ap.add_argument("--labels", type=Path, help="정답 CSV(id + 라벨 열)")
    ap.add_argument("--label-col", default="majority")
    ap.add_argument("--snapshot", type=Path, default=None, help="기본: <data-root>/eval/snapshots/same_event_v1_dev/pairs.jsonl")
    ap.add_argument("--data-root", type=Path, default=DATA_ROOT, help="DB·스냅숏이 있는 저장소(읽기만)")
    ap.add_argument("--db", type=Path, default=None)
    ap.add_argument("--variants", default="K0,K1,K3,K2s,K2a3,K4,K5,K5+cap=300,K5k2,K6,K7,K7n,K7n_v2",
                    help="쉼표로 나눈 변형. 변형 안의 덮기는 +키=값(예: K5+cap=300+cannot_conf=0.7)")
    ap.add_argument("--decider", default="haiku:decide")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--decide-dir", type=Path, default=DECIDE_DIR)
    ap.add_argument("--cache-dir", type=Path, default=CACHE_DIR)
    ap.add_argument("--json", type=Path, default=None, help="쌍별 결과를 JSON으로")
    a = ap.parse_args(argv)

    from trendsit.core import config

    cfg = config.load("brief.yaml")
    snap = a.snapshot or a.data_root / "eval" / "snapshots" / "same_event_v1_dev" / "pairs.jsonl"
    sample = load_snapshot(snap)
    weeks_needed = sorted({s["week"] for s in sample})
    weeks = load_weeks(a.db or a.data_root / "data" / "trendsit.db", weeks_needed, a.cache_dir)
    variants = [parse_variant(x) for x in a.variants.split(",") if x]
    if a.cmd == "fill":
        same = [v for v in variants if v.decider == a.decider]
        fill(weeks, a.decider, same, cfg, a.workers, a.limit, a.decide_dir)
        return 0
    if a.labels is None:
        print("--labels 필요", file=sys.stderr)
        return 2
    labels = load_labels(a.labels, a.label_col)
    res = evaluate(weeks, sample, labels, variants, cfg, a.decide_dir, strata_weights(snap.parent / "meta.json"))
    print(f"표본 {len(sample)}쌍, 채점 {res[0]['score']['n']}쌍(정답 {a.labels.name}:{a.label_col}, s "
          f"{sum(v == 's' for v in labels.values())})")
    for r in res:
        if r["check"] is not None:
            print(f"K0 재현 검사: 스냅숏 cluster_same_v0와 다른 쌍 {r['check']}")
    print(table(res))
    print()
    print(strata_table(res))
    print()
    print(errors_table(res))
    for r in res:
        if r["stats"]:
            st = r["stats"]
            print(f"{r['variant'].decider}: 호출당 ${st['usd']:.5f}, {st['sec']:.1f}초, 같다 비율 {st['same_rate']:.2f}")
    if a.json:
        a.json.write_text(json.dumps({r["variant"].name: r["score"]["rows"] for r in res}, ensure_ascii=False, indent=1),
                          encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
