"""관련성 판정 재생 벤치(기획 121 R절, 113 5장): dev 스냅숏을 고정하고 판정 방식만 바꿔 끼우며 비교한다.

    uv run python -m eval.relevance_bench --gold ~/Claude/projects/trendsit/eval/labels/relevance_v1_dev.consensus.csv
    uv run python -m eval.relevance_bench --gold <gold.csv> --llm claude,qwen     # 중간대 LLM(V5)까지
    uv run python -m eval.relevance_bench                                         # 정답 없이 판정 수만(동작 확인)

- 데이터 폴더(--data, 기본 환경 변수 TRENDSIT_EVAL_DATA 또는 저장소 eval/)의 snapshots/relevance_v1_dev/items.jsonl과
  labels/relevance_v1_dev.todo.csv(채점 대상 200건)를 읽기만 한다. DB는 열지 않는다
- 정답 파일은 인자로: 합의(`id, majority`), gold(`id, label`), 사람 라벨(`item_id, label`) 형식을 알아서 읽는다. 양성 = k
- 채점 대상은 "그 글이 요약(item_card) 단계로 넘어가는가". V0만 운영 그대로(판정 행이 없는 글 = drop),
  나머지는 모든 글을 다시 판정한다
- 임베딩·리랭커 점수와 LLM 답은 --cache(기본 /tmp/trendsit_relevance_bench)에 저장해 다시 계산·호출하지 않는다
- 문턱을 dev에서 고르는 변형은 같은 dev 수치(낙관적)와 5겹 교차 검증 수치를 같이 적는다
- OpenRouter 지출은 공용 장부(~/.config/trendsit/bench_spend.json, 파일 잠금)에 호출마다 더하고 상한에서 멈춘다
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import math
import os
import random
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from trendsit.collect.keywords import KeywordMatcher
from trendsit.core import config
from trendsit.core.config import KeywordsConfig
from trendsit.filter import relevance_v2 as rv2

from .relevance_bench_reps import LocalDeferred, OutsideWindow
from .relevance_common import KST, ROOT, load_snapshot
from .score_relevance import metrics

DATA = Path(os.environ.get("TRENDSIT_EVAL_DATA") or ROOT / "eval")
CACHE = Path("/tmp/trendsit_relevance_bench")
LEDGER = Path.home() / ".config" / "trendsit" / "bench_spend.json"
LANE = "relevance"
CAP_MAIN, CAP_TEMP = 5.0, 8.0
REPORTS = ROOT / "reports" / "eval"
FOLDS, CV_REPEATS = 5, 5


# ---------- 입력 ----------
def load_gold(path: Path) -> dict[int, bool]:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {}
    cols = rows[0].keys()
    idc = "id" if "id" in cols else "item_id"
    lab = "majority" if "majority" in cols else "label"
    out = {}
    for r in rows:
        if r.get("relabel_of") or r.get("labeler"):
            continue  # 사람 라벨 파일의 재라벨·심판 줄
        v = (r.get(lab) or "").strip()
        if v in ("k", "d") and str(r[idc]).isdigit():
            out[int(r[idc])] = v == "k"
    return out


def load_items(data: Path, split: str = "dev") -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """(채점 대상 글들(todo 순서, stratum 붙임), 스냅숏 전체)."""
    snap = load_snapshot(data / "snapshots" / f"relevance_v1_{split}" / "items.jsonl")
    with (data / "labels" / f"relevance_v1_{split}.todo.csv").open(encoding="utf-8", newline="") as f:
        todo = list(csv.DictReader(f))
    items = []
    for t in todo:
        rec = dict(snap[int(t["item_id"])])
        rec["stratum"] = t["stratum"]
        items.append(rec)
    return items, snap


# ---------- 캐시 ----------
class Cache:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _p(self, name: str) -> Path:
        return self.root / f"{name}.json"

    def get(self, name: str) -> Any:
        p = self._p(name)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def put(self, name: str, value: Any) -> None:
        tmp = self._p(name).with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._p(name))


def _h(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


# ---------- 특징 ----------
@dataclass
class Bench:
    items: list[dict[str, Any]]
    snap: dict[int, dict[str, Any]]
    cache: Cache
    criteria: Path
    flt: Any = None
    kw0: KeywordsConfig | None = None
    v2: rv2.RelevanceV2 | None = None
    timings: dict[str, float] = field(default_factory=dict)
    local: str = "cache"  # cache: 로컬 추론 결과는 캐시에 있을 때만 / run: 시간 창 안에서 계산
    _embedder: Any = None
    _qembedder: Any = None
    _reranker: Any = None

    def __post_init__(self) -> None:
        self.flt = config.load("filter.yaml")
        self.kw0 = config.load("keywords.yaml")
        self.v2 = self.flt.relevance_v2
        PATTERNS[:] = self.v2.strip_patterns

    # 임베딩 ------------------------------------------------------------
    def embedder(self) -> Any:
        if self._embedder is None:
            from trendsit.filter.embed import make_embedder
            self._embedder = make_embedder("real", self.flt)
        return self._embedder

    def embed(self, name: str, texts: dict[int, str], queries: list[str]) -> tuple[dict[int, list[float]], list[list[float]]]:
        """글 벡터와 쿼리 벡터를 따로 캐시한다(같은 글 묶음이면 쿼리만 바꿔도 글은 다시 계산하지 않음).

        local "cache"면 글 벡터는 캐시에 있을 때만(없으면 LocalDeferred). 쿼리(키워드 13개 안팎)는 CPU에서 바로 계산한다."""
        dkey = f"embdocs_{_h(self.flt.model, sorted(texts.items()))}"
        qkey = f"embq_{_h(self.flt.model, self.flt.instruction, queries)}"
        docs, q = self.cache.get(dkey), self.cache.get(qkey)
        if docs is None:
            self.check_local(f"임베딩 {name}({len(texts)}건)")
            emb = self.embedder()
            t0 = time.monotonic()
            ids = sorted(texts)
            vecs = emb.embed_docs([texts[i] for i in ids])
            docs = {"docs": {str(i): v for i, v in zip(ids, vecs, strict=True)}, "sec": time.monotonic() - t0, "n": len(ids)}
            self.cache.put(dkey, docs)
        if q is None:
            q = self.query_embedder().embed_queries(queries)
            self.cache.put(qkey, q)
        self.timings[f"emb_{name}"] = docs["sec"] / max(docs["n"], 1)
        return {int(k): v for k, v in docs["docs"].items()}, q

    def query_embedder(self) -> Any:
        """쿼리 몇 개는 CPU로(로컬 추론 시간 창과 무관하게 몇 초). 글 벡터와의 차이는 장치 간 0.01 안(S2 N5)."""
        if self.local == "run":
            return self.embedder()
        if self._qembedder is None:
            from trendsit.filter.embed import make_embedder
            self._qembedder = make_embedder("real", self.flt, device="cpu")
        return self._qembedder

    def check_local(self, what: str) -> None:
        """로컬 모델 추론(리랭커·글 임베딩 대량)은 local "run"이고 시간 창 안일 때만(121 R 일정 변경 11/30)."""
        if self.local != "run":
            raise LocalDeferred(what)
        if not in_window():
            raise OutsideWindow(what)

    # 리랭커 ------------------------------------------------------------
    def reranker(self) -> Any:
        if self._reranker is None:
            from trendsit.filter.rerank import make_reranker
            self._reranker = make_reranker("real", self.v2.rerank_model, self.v2.rerank_instruction,
                                           batch_size=self.v2.rerank_batch_size, max_length=self.v2.rerank_max_length,
                                           dtype=self.v2.rerank_dtype)
        return self._reranker

    def rerank_key(self, name: str, docs: dict[int, str], queries: dict[str, str]) -> str:
        dt = "" if self.v2.rerank_dtype == "float32" else self.v2.rerank_dtype  # float32 캐시 키는 처음 것 그대로
        return (f"rr_{name}_{_h(self.v2.rerank_model, self.v2.rerank_instruction, sorted(docs.items()), sorted(queries.items()))}"
                + (f"_{dt}_{self.v2.rerank_max_length}" if dt or self.v2.rerank_max_length != 1024 else ""))

    def rerank(self, name: str, docs: dict[int, str], queries: dict[str, str], chunk: int = 10) -> dict[int, dict[str, float]]:
        """글 chunk건씩 계산해 중간 결과를 저장한다(이어 하기). 묶음마다 시간 창을 다시 본다."""
        key = self.rerank_key(name, docs, queries)
        got = self.cache.get(key)
        if got is None:
            part = self.cache.get(key + "_partial") or {"scores": {}, "sec": 0.0, "pairs": 0}
            ids, kids = sorted(docs), list(queries)
            todo = [i for i in ids if str(i) not in part["scores"]]
            for start in range(0, len(todo), chunk):
                self.check_local(f"리랭커 {name}(남은 글 {len(todo) - start}건)")
                rr = self.reranker()
                sub = todo[start:start + chunk]
                pairs = [(queries[k], docs[i]) for i in sub for k in kids]
                t0 = time.monotonic()
                scores = rr.score(pairs)
                part["sec"] += time.monotonic() - t0
                part["pairs"] += len(pairs)
                for n, i in enumerate(sub):
                    part["scores"][str(i)] = {k: scores[n * len(kids) + j] for j, k in enumerate(kids)}
                part["device"] = rr.device
                self.cache.put(key + "_partial", part)
                print(f"  리랭커 {name}: {len(part['scores'])}/{len(ids)}건, {part['sec']:.0f}초", file=sys.stderr)
            got = {"scores": part["scores"], "sec": part["sec"], "n": len(ids), "pairs": part["pairs"],
                   "device": part.get("device", "")}
            self.cache.put(key, got)
        self.timings[f"rr_{name}"] = got["sec"] / max(got["n"], 1)
        self.timings[f"rr_{name}_pair"] = got["sec"] / max(got["pairs"], 1)
        return {int(k): v for k, v in got["scores"].items()}


# 로컬 추론 시간 창(한국 시간): 00:00~01:40, 02:50~07:00. 01:40~02:50은 밤 자동 수집(02:00)과 겹치지 않게 비운다
WINDOWS = ((0, 0, 1, 40), (2, 50, 7, 0))


def in_window(now: datetime | None = None) -> bool:
    t = (now or datetime.now(KST)).astimezone(KST)
    m = t.hour * 60 + t.minute
    return any(h1 * 60 + m1 <= m < h2 * 60 + m2 for h1, m1, h2, m2 in WINDOWS)


# ---------- 판정 하나 ----------
@dataclass
class Pred:
    keep: bool
    score: float | None = None
    reason: str = ""
    llm: int = 0
    cost: float = 0.0


Preds = dict[int, Pred]


PATTERNS: list[str] = []  # Bench가 설정의 relevance_v2.strip_patterns로 채운다


def doc_of(rec: dict[str, Any], clean: bool, doc_chars: int) -> str:
    """운영 doc_text와 같은 조립(글 = 제목 + 요약 + 본문 앞 doc_chars자, 영상 = 제목 + 설명). clean이면 꼬리 문구 제거."""
    body = rec.get("text_head") or ""
    summ = rec.get("summary_feed") or ""
    if clean:
        body, summ = rv2.strip_boilerplate(body, PATTERNS), rv2.strip_boilerplate(summ, PATTERNS)
    if rec["channel"] == "video":
        parts = [rec["title"], body or summ]
    else:
        parts = [rec["title"], summ, body[:doc_chars]]
    return "\n".join(p.strip() for p in parts if p and p.strip())


def kw_match(rec: dict[str, Any], kw: KeywordsConfig, clean: bool) -> tuple[str, str | None]:
    body, summ = rec.get("text_head") or "", rec.get("summary_feed") or ""
    if clean:
        body, summ = rv2.strip_boilerplate(body, PATTERNS), rv2.strip_boilerplate(summ, PATTERNS)
    m = KeywordMatcher(kw).match(rec["title"], summ, body)
    return m.filter_status, m.filter_reason


def emb_scores(b: Bench, name: str, clean: bool, interests: list[tuple[str, str]]) -> dict[int, tuple[float, str]]:
    from trendsit.filter.embed import best_interest

    texts = {r["id"]: doc_of(r, clean, b.flt.doc_chars) for r in b.items}
    vecs, q = b.embed(name, texts, [t for _, t in interests])
    ints = list(zip([k for k, _ in interests], q, strict=True))
    return {i: best_interest(v, ints) for i, v in vecs.items()}


def decide_v0(status: str, reason: str | None, score: float, drop_below: float, rescue_above: float,
              rescue_excluded: bool = False) -> tuple[bool, str]:
    """운영과 같은 규칙(trendsit.filter.relevance_v2.decide). rescue_excluded면 제외어 탈락도 되살릴 수 있다."""
    d, r = rv2.decide(status, reason, score, drop_below, rescue_above, rescue_excluded)
    return d == "keep", r


# ---------- 문턱 고르기·교차 검증 ----------
def objective(pairs: list[tuple[bool, bool]], target_recall: float = 0.90) -> tuple[int, float, float]:
    """재현율 ≥ 목표면 (1, 정밀도, 재현율), 아니면 (0, F1, 재현율). 큰 것이 좋다."""
    m = metrics(pairs)
    if m["recall"] is not None and m["recall"] >= target_recall:
        return 1, m["precision"] or 0.0, m["recall"]
    return 0, m["f1"] or 0.0, m["recall"] or 0.0


def tune(rows: list[tuple[int, bool]], grid: list[Any], rule: Callable[[int, Any], bool]) -> Any:
    best, best_v = None, None
    for g in grid:
        v = objective([(y, rule(i, g)) for i, y in rows])
        if best_v is None or v > best_v:
            best, best_v = g, v
    return best


def cv_preds(ids: list[int], gold: dict[int, bool], grid: list[Any], rule: Callable[[int, Any], bool],
             seed: int) -> dict[int, bool]:
    """층별로 섞은 5겹: 각 겹을 나머지로 고른 문턱으로 판정."""
    rng = random.Random(seed)
    pos = [i for i in ids if gold[i]]
    neg = [i for i in ids if not gold[i]]
    rng.shuffle(pos)
    rng.shuffle(neg)
    folds = [pos[k::FOLDS] + neg[k::FOLDS] for k in range(FOLDS)]
    out = {}
    for k in range(FOLDS):
        test = set(folds[k])
        train = [(i, gold[i]) for i in ids if i not in test]
        g = tune(train, grid, rule)
        for i in test:
            out[i] = rule(i, g)
    return out


# ---------- LLM 판정(V5) ----------
class Ledger:
    """공용 장부 {"main_usd","temp_usd","by_lane":{…}}. 쓰기마다 파일 잠금. 주 키 상한 뒤 임시 키."""

    def __init__(self, path: Path = LEDGER):
        self.path = path

    def _rw(self, fn: Callable[[dict[str, Any]], Any]) -> Any:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
            data.setdefault("main_usd", 0.0)
            data.setdefault("temp_usd", 0.0)
            data.setdefault("by_lane", {})
            res = fn(data)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            return res

    def key_env(self, reserve: float = 0.01) -> str:
        """장부의 policy를 호출마다 읽는다. weighted면 (누적 − since) / weight가 작은 키, 상한에 닿은 키는 빼고,
        둘 다 닿으면 멈춘다. policy가 없으면 예전 방식(주 키 → 임시 키)."""
        def pick(d: dict[str, Any]) -> str:
            pol = d.get("policy") or {}
            caps = pol.get("caps") or {"main": CAP_MAIN, "temp": CAP_TEMP}
            ok = {k: d[f"{k}_usd"] + reserve <= float(caps.get(k, 0)) for k in ("main", "temp")}
            if not any(ok.values()):
                raise RuntimeError(f"OpenRouter 상한 도달(주 ${d['main_usd']:.2f}/{caps.get('main')}, "
                                   f"임시 ${d['temp_usd']:.2f}/{caps.get('temp')})")
            if pol.get("mode") == "weighted":
                w, since = pol.get("weights") or {}, pol.get("since") or {}
                load = {k: (d[f"{k}_usd"] - float(since.get(f"{k}_usd", 0))) / max(float(w.get(k, 1)), 1e-9)
                        for k in ("main", "temp") if ok[k]}
                k = min(load, key=lambda x: (load[x], x != "temp"))
            else:
                k = "main" if ok["main"] else "temp"
            return "OPENROUTER_API_KEY" if k == "main" else "OPENROUTER_API_KEY_TEMP"
        return self._rw(pick)

    def add(self, key_env: str, usd: float) -> None:
        def upd(d: dict[str, Any]) -> None:
            which = "temp_usd" if key_env.endswith("_TEMP") else "main_usd"
            d[which] += usd
            lane = d["by_lane"].get(LANE)
            if not isinstance(lane, dict):  # 레인 몫은 다른 레인과 같은 형식 {"main_usd": …, "temp_usd": …}
                lane = d["by_lane"][LANE] = {"main_usd": float(lane or 0.0)}
            lane[which] = lane.get(which, 0.0) + usd
            d["updated_at"] = datetime.now(KST).isoformat(timespec="seconds")
        self._rw(upd)


@dataclass
class Judge:
    slug: str
    model_id: str
    call: Callable[[str, str, dict[str, Any]], Any]
    route: str


def make_judges(names: list[str], ledger: Ledger) -> list[Judge]:
    from .llm_clients import AnthropicClient, OpenRouterClient

    out = []
    for n in names:
        if n == "claude":
            # 라벨러 3종 중 opus와 같은 모델이면 합의 정답과 겹친다 → 더 싼 다른 Claude(sonnet 5.5)로 실험
            c = AnthropicClient("claude-sonnet-5-5", effort="low", max_tokens=2000, log=lambda s: print(s, file=sys.stderr))
            out.append(Judge("claude", "claude-sonnet-5-5", c.call, "anthropic"))
        elif n == "qwen":
            spec = config.load("models.yaml").models["generate"]  # 운영 모델 그대로(모델 이름을 코드에 박지 않음)
            holder = threading.local()  # 키 고르기와 사용액 기록이 같은 스레드에서(동시 호출에서도 키별로 맞게)

            def key(holder: Any = holder) -> str | None:
                holder.env = ledger.key_env()
                return config.get_secret(holder.env)

            c = OpenRouterClient(spec.id, temperature=0.0, max_tokens=1500, api_key=key)
            base_body = c.body

            def body(system: str, user: str, schema: dict[str, Any], _b: Any = base_body, _s: Any = spec) -> dict[str, Any]:
                bd = _b(system, user, schema)
                bd["reasoning"] = {"enabled": False}
                if _s.provider is not None:
                    bd["provider"] = _s.provider.model_dump(exclude_none=True) | {"require_parameters": True}
                return bd

            c.body = body  # type: ignore[method-assign]

            def call(system: str, user: str, schema: dict[str, Any], _c: Any = c, holder: Any = holder) -> Any:
                rep = _c.call(system, user, schema)
                ledger.add(getattr(holder, "env", "OPENROUTER_API_KEY"), rep.cost_usd)
                return rep

            out.append(Judge("qwen", spec.id, call, "openrouter"))
        else:
            raise SystemExit(f"모르는 --llm {n} (claude, qwen)")
    return out


def sonnet_cost(opus_cost: float) -> float:
    """llm_clients.AnthropicClient는 Opus 5.5 단가로 센다. Sonnet 5.5는 입력·출력·캐시 모두 정확히 절반(claude-api 가격표)."""
    return opus_cost / 2


def llm_answers(b: Bench, judges: list[Judge], ids: list[int], workers: int = 4,
                system: Callable[[str], str] | None = None) -> dict[str, dict[int, dict[str, Any]]]:
    """system: 사람 기준 프롬프트 → 바꾼 프롬프트(키워드 표현 실험). 없으면 라벨러와 같은 프롬프트."""
    from dataclasses import replace

    from .llm_label import relevance_mode, with_backoff

    mode = relevance_mode(b.criteria)
    if system is not None:
        mode = replace(mode, system=system(mode.system))
    out: dict[str, dict[int, dict[str, Any]]] = {}
    recs = {r["id"]: r for r in b.items}
    for j in judges:
        key = f"llm_{j.slug}_{j.model_id.replace('/', '_')}_{mode.prompt_hash}"
        have = {int(k): v for k, v in (b.cache.get(key) or {}).items()}
        todo = [i for i in ids if i not in have or have[i].get("error")]

        def one(i: int, j: Judge = j) -> tuple[int, dict[str, Any]]:
            t0 = time.monotonic()
            try:
                rep = with_backoff(lambda: j.call(mode.system, mode.render(recs[i]), mode.schema))
                obj = mode.validate(json.loads(rep.text))
                cost = sonnet_cost(rep.cost_usd) if j.route == "anthropic" else rep.cost_usd
                return i, {"label": obj["label"], "why": obj["why"], "cost": cost, "sec": time.monotonic() - t0,
                           "tokens": [rep.tokens_in, rep.tokens_out]}
            except Exception as e:  # noqa: BLE001 — 한 건 실패는 기록하고 다음 실행에서 다시 부른다
                return i, {"error": f"{type(e).__name__}: {str(e)[:120]}", "sec": time.monotonic() - t0}

        if todo:
            print(f"LLM {j.slug}({j.model_id}) {len(todo)}건 호출", file=sys.stderr)
            with ThreadPoolExecutor(workers) as ex:
                for n, (i, res) in enumerate(ex.map(one, todo), 1):
                    have[i] = res
                    if n % 20 == 0 or n == len(todo):
                        b.cache.put(key, {str(k): v for k, v in have.items()})
                        spent = sum(v.get("cost", 0) for v in have.values())
                        print(f"  {n}/{len(todo)} 누적 ${spent:.4f}", file=sys.stderr)
        out[j.slug] = have
    return out


# ---------- 변형 ----------
@dataclass
class Variant:
    key: str
    title: str
    why: str  # 왜 나아질 것이라 보는가(한두 줄)
    preds: Preds
    tuned: str = ""  # dev에서 고른 문턱(있으면)
    cv: dict[int, list[bool]] | None = None  # 반복 교차 검증 판정
    sec_per_item: float | None = None
    llm_calls: int = 0
    cost: float = 0.0


def run_variants(b: Bench, gold: dict[int, bool], llm: list[str]) -> list[Variant]:
    flt, v2 = b.flt, b.v2
    items = b.items
    ids = [r["id"] for r in items]
    gids = [i for i in ids if i in gold]
    recs = {r["id"]: r for r in items}
    V: list[Variant] = []

    # V0 운영 그대로
    p0 = {r["id"]: Pred(r["decision_v0"] == "keep", r["score_v0"], r["reason_v0"]) for r in items}
    V.append(Variant("V0", "운영 그대로(키워드 → 임베딩 0.30/0.50, 판정 행 없는 글 = drop)", "기준선", p0))
    V.append(Variant("V0+card_high", "V0 ∧ 글 카드 relevance high", "카드 LLM 판정을 거름망으로(카드 없는 글 drop)",
                     {i: Pred(p.keep and recs[i]["card_relevance"] == "high") for i, p in p0.items()}))
    V.append(Variant("V0+card_hm", "V0 ∧ 글 카드 relevance high·mid", "low(홍보·행사·키워드 밖)만 뺀다",
                     {i: Pred(p.keep and recs[i]["card_relevance"] in ("high", "mid")) for i, p in p0.items()}))

    ints0 = [(x.keyword_id, x.text) for x in flt.interests]
    e0 = emb_scores(b, "v0raw", False, ints0)
    kw0 = {r["id"]: kw_match(r, b.kw0, False) for r in items}

    def keyword_variant(key: str, title: str, why: str, kw: dict[int, tuple[str, str | None]],
                        es: dict[int, tuple[float, str]], rescue_excl: bool = False,
                        th: tuple[float, float] | None = None) -> Variant:
        db, ra = th or (flt.drop_below, flt.rescue_above)
        pr = {}
        for i in ids:
            keep, reason = decide_v0(kw[i][0], kw[i][1], es[i][0], db, ra, rescue_excl)
            pr[i] = Pred(keep, es[i][0], reason)
        return Variant(key, title, why, pr, sec_per_item=b.timings.get("emb_v0raw"))

    # V0r: 벤치 코드로 다시 계산한 V0(판정 행 없는 글도 판정) = V1a. 운영 재현 확인 겸용
    V.append(keyword_variant("V1a", "V0 + 판정 행 없는 글도 판정(unscored 수리만)",
                             "unscored는 판정 전에 빠진 글이다. 판정만 받게 해도 keep 글이 돌아온다", kw0, e0))
    # 임베딩 입력은 바꾸지 않는다: item_embeddings는 묶기(S5)도 쓰고, 꼬리 문구는 본문 앞 1,000자 밖이라 영향이 거의 없다
    e1 = e0
    kw1b = {r["id"]: kw_match(r, b.kw0, True) for r in items}
    V.append(keyword_variant("V1b", "V1a + AI타임스 꼬리 문구 제거(키워드·임베딩 입력 모두)",
                             "'Powered by AItimes AI Solution'·'AI타임스' 서명이 ai-general 별칭 AI에 걸려 지역 기사가 통과한다(키워드 입력만 정리)",
                             kw1b, e1))
    kwc = rv2.keywords_with_aliases(b.kw0, v2.extra_aliases)
    kw1c = {r["id"]: kw_match(r, kwc, True) for r in items}
    V.append(keyword_variant("V1c", "V1b + 한국어 표기·Copilot 별칭",
                             "클로드·제미나이·앤트로픽·오픈AI·코파일럿 표기가 별칭에 없어 본문 제외어에 걸리거나 no_keyword가 된다",
                             kw1c, e1))
    V.append(keyword_variant("V1", "V1c + 제외어 탈락도 임베딩으로 되살림(no_keyword와 같게)",
                             "제외어(주가·정치·채용…)는 본문 한 줄에도 걸려 AI 기사(엔비디아 CEO 사임, METR 연구)를 지운다. 점수가 높으면 살린다",
                             kw1c, e1, rescue_excl=True))

    # 문턱 재조정(V1 구조 그대로, dev에서 두 문턱을 고름)
    grid2 = [(d, r) for d in [x / 100 for x in range(20, 46, 2)] for r in [x / 100 for x in range(30, 66, 2)] if r >= d]

    def v1_rule(i: int, g: tuple[float, float]) -> bool:
        return decide_v0(kw1c[i][0], kw1c[i][1], e1[i][0], g[0], g[1], True)[0]

    g1 = tune([(i, gold[i]) for i in gids], grid2, v1_rule) if gids else (flt.drop_below, flt.rescue_above)
    v = keyword_variant("V1t", "V1 + 두 문턱 dev 재조정", "문턱은 라벨 없이 둔 잠정값이다(filter.yaml thresholds_status)",
                        kw1c, e1, rescue_excl=True, th=g1)
    v.tuned = f"drop_below {g1[0]:.2f}, rescue_above {g1[1]:.2f}"
    v.cv = _cv(gids, gold, grid2, v1_rule) if gids else None
    V.append(v)

    # V2 기준 문서 정의로 관심사 문구 교체
    ints2 = [(k, t) for k, t in rv2.criteria_interests(v2).items()]
    e2 = emb_scores(b, "v2raw", False, ints2)
    V.append(keyword_variant("V2", "V1 + 관심사 문구를 확정 기준(정의 + 해당하는 글 + 2.1 해석)으로",
                             "임베딩 쿼리가 '해당하는 글' 구분과 확정 해석을 담으면 경계(고객 사례·과학 AI·로봇)가 쿼리에서 멀어진다",
                             kw1c, e2, rescue_excl=True))

    def v2_rule(i: int, g: tuple[float, float]) -> bool:
        return decide_v0(kw1c[i][0], kw1c[i][1], e2[i][0], g[0], g[1], True)[0]

    g2 = tune([(i, gold[i]) for i in gids], grid2, v2_rule) if gids else (flt.drop_below, flt.rescue_above)
    v = keyword_variant("V2t", "V2 + 두 문턱 dev 재조정", "새 쿼리는 점수 분포가 달라 문턱도 다시 골라야 한다",
                        kw1c, e2, rescue_excl=True, th=g2)
    v.tuned = f"drop_below {g2[0]:.2f}, rescue_above {g2[1]:.2f}"
    v.cv = _cv(gids, gold, grid2, v2_rule) if gids else None
    V.append(v)

    # 임베딩 단독(키워드 단계 없이 한 문턱) — 리랭커 단독과 같은 조건의 비교용
    grid1 = [x / 100 for x in range(20, 70)]

    def e2_rule(i: int, t: float) -> bool:
        return e2[i][0] >= t

    t = tune([(i, gold[i]) for i in gids], grid1, e2_rule) if gids else 0.4
    v = Variant("V2s", "V2 임베딩 점수 단독(키워드 단계 없음), 문턱 dev", "키워드 그물 없이 점수 하나로 가르면 별칭 누락의 영향이 없다",
                {i: Pred(e2[i][0] >= t, e2[i][0]) for i in ids}, tuned=f"{t:.2f}",
                cv=_cv(gids, gold, grid1, e2_rule) if gids else None, sec_per_item=b.timings.get("emb_v2raw"))
    V.append(v)

    # V3 BM25 상대 문턱
    t0 = time.monotonic()
    crit = rv2.criteria_interests(v2)
    queries = [f"{crit.get(k.id, '')} {' '.join(k.aliases)}" for k in kwc.keywords]  # 정의 문구 + 별칭
    bm = rv2.bm25_relative([doc_of(r, True, flt.doc_chars) for r in b.snap.values()],
                           [r["day"] for r in b.snap.values()], queries)
    bm_by_id = dict(zip(b.snap.keys(), bm, strict=True))
    bm_sec = (time.monotonic() - t0) / len(b.snap)
    V.append(Variant("V3", "BM25 상대 문턱(그날 최고점의 50%)", "gpt-researcher context_filter에서 임베딩을 이긴 0원 기준선. 낱말 일치라 언급만인 글에 약할 수 있다",
                     {i: Pred(bm_by_id[i] >= 0.5, bm_by_id[i]) for i in ids}, sec_per_item=bm_sec))
    grid_bm = [x / 100 for x in range(5, 95, 5)]

    def bm_rule(i: int, t: float) -> bool:
        return bm_by_id[i] >= t

    t = tune([(i, gold[i]) for i in gids], grid_bm, bm_rule) if gids else 0.5
    V.append(Variant("V3t", "BM25 상대 문턱, 비율 dev", "비율을 데이터로", {i: Pred(bm_by_id[i] >= t, bm_by_id[i]) for i in ids},
                     tuned=f"{t:.2f}", cv=_cv(gids, gold, grid_bm, bm_rule) if gids else None, sec_per_item=bm_sec))

    # V4 리랭커
    docs = {r["id"]: doc_of(r, True, flt.doc_chars) for r in items}
    rr = b.rerank("crit", docs, rv2.criteria_interests(v2))
    rr_max = {i: max(s.values()) for i, s in rr.items()}
    # 임베딩 상위 3개 관심사만(112 8.4 설계)
    top3 = {}
    for i in ids:
        order = sorted(e2_all(b, ints2)[i].items(), key=lambda kv: -kv[1])[:3]
        top3[i] = max(rr[i][k] for k, _ in order)
    # 리랭커 yes 확률은 0 근처에 몰려 있어(대부분 0.05 아래) 고정 간격 대신 점수 분위수를 문턱 후보로
    grid_rr = quantile_grid(list(rr_max.values()))
    for key, sc, title in (("V4", rr_max, "리랭커 단독(13개 정의 모두, yes 확률 최댓값)"),
                           ("V4top3", top3, "리랭커 단독(임베딩 상위 3개 정의만)")):
        def rr_rule(i: int, t: float, sc: dict[int, float] = sc) -> bool:
            return sc[i] >= t

        t = tune([(i, gold[i]) for i in gids], grid_rr, rr_rule) if gids else 0.5
        n_pairs = 3 if key == "V4top3" else 13
        V.append(Variant(key, title + ", 문턱 dev",
                         "교차 인코더는 쿼리(정의)와 글을 함께 읽어 '주제인가 언급인가'를 임베딩보다 잘 가른다(Qwen3-Reranker, 112 8.4)",
                         {i: Pred(sc[i] >= t, sc[i]) for i in ids}, tuned=f"{t:.5f}",
                         cv=_cv(gids, gold, grid_rr, rr_rule) if gids else None,
                         sec_per_item=b.timings.get("rr_crit_pair", 0) * n_pairs))

    # V4 + V1 그물: 키워드 통과 또는 리랭커
    # (조합) V1 키워드 그물 ∧ 리랭커 문턱
    def comb_rule(i: int, t: float) -> bool:
        return rr_max[i] >= t and (kw1c[i][0] == "pass" or e1[i][0] >= flt.drop_below)

    t = tune([(i, gold[i]) for i in gids], grid_rr, comb_rule) if gids else 0.5
    V.append(Variant("V1+V4", "V1 그물(키워드 통과 또는 임베딩 ≥ 0.30) ∧ 리랭커 문턱", "그물로 회수, 리랭커로 정밀도",
                     {i: Pred(comb_rule(i, t), rr_max[i]) for i in ids}, tuned=f"{t:.5f}",
                     cv=_cv(gids, gold, grid_rr, comb_rule) if gids else None,
                     sec_per_item=(b.timings.get("rr_crit_pair", 0) * 13 + b.timings.get("emb_v0raw", 0))))

    # V5 캐스케이드: 리랭커 → 보정(isotonic, 교차 검증) → 중간대만 LLM
    if llm:
        judges = make_judges(llm, Ledger())
        ans = llm_answers(b, judges, ids)
        for j in judges:
            a = ans[j.slug]
            ok = {i: a[i]["label"] == "k" for i in ids if "label" in a.get(i, {})}
            cost = sum(a[i].get("cost", 0) for i in ids if i in a)
            sec = sum(a[i].get("sec", 0) for i in ids if i in a) / max(len(ids), 1)
            V.append(Variant(f"LLM-{j.slug}", f"LLM 전수 판정({j.model_id}, 기준 문서 프롬프트)",
                             "정확도 상한·비용 참고(113 V4). 라벨러와 같은 프롬프트라 합의 정답에 유리하다",
                             {i: Pred(ok.get(i, False), None, a.get(i, {}).get("why", a.get(i, {}).get("error", "")), 1,
                                      a.get(i, {}).get("cost", 0)) for i in ids},
                             sec_per_item=sec, llm_calls=len(ids), cost=cost))
            for lo, hi in v2.cascade_bands:
                V.append(cascade(b, gold, ids, gids, rr_max, a, j, lo, hi))
    return V


def quantile_grid(values: list[float], n: int = 80) -> list[float]:
    v = sorted(values)
    return sorted({v[min(len(v) - 1, int(len(v) * k / n))] for k in range(n)})


_E2: dict[str, Any] = {}


def e2_all(b: Bench, ints2: list[tuple[str, str]]) -> dict[int, dict[str, float]]:
    """관심사별 코사인 전부(상위 3개 고르기용)."""
    from trendsit.filter.embed import cosine

    if "v" not in _E2:
        texts = {r["id"]: doc_of(r, False, b.flt.doc_chars) for r in b.items}
        vecs, q = b.embed("v2raw", texts, [t for _, t in ints2])
        _E2["v"] = {i: {k: cosine(v, qq) for (k, _), qq in zip(ints2, q, strict=True)} for i, v in vecs.items()}
    return _E2["v"]


def _cv(gids: list[int], gold: dict[int, bool], grid: list[Any], rule: Callable[[int, Any], bool]) -> dict[int, list[bool]]:
    out: dict[int, list[bool]] = {i: [] for i in gids}
    for rep in range(CV_REPEATS):
        for i, p in cv_preds(gids, gold, grid, rule, seed=45 + rep).items():
            out[i].append(p)
    return out


def cascade(b: Bench, gold: dict[int, bool], ids: list[int], gids: list[int], score: dict[int, float],
            ans: dict[int, dict[str, Any]], j: Judge, lo: float, hi: float) -> Variant:
    """보정 p(리랭커 점수 → isotonic, 각 겹을 나머지로 맞춤) ≥ hi keep, ≤ lo drop, 사이만 LLM. dev 전체로 맞춘 판정도 같이."""
    from sklearn.isotonic import IsotonicRegression

    def fit(train: list[int]) -> Any:
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1)
        iso.fit([score[i] for i in train], [1.0 if gold[i] else 0.0 for i in train])
        return iso

    def decide(i: int, iso: Any) -> Pred:
        p = float(iso.predict([score[i]])[0])
        if p >= hi:
            return Pred(True, p, "p≥hi")
        if p <= lo:
            return Pred(False, p, "p≤lo")
        a = ans.get(i, {})
        return Pred(a.get("label") == "k", p, "llm", 1, a.get("cost", 0.0))

    iso_all = fit(gids) if gids else None
    preds = {i: decide(i, iso_all) for i in ids} if iso_all else {}
    cv: dict[int, list[bool]] = {i: [] for i in gids}
    calls_cv = []
    for rep in range(CV_REPEATS):
        rng = random.Random(45 + rep)
        pos, neg = [i for i in gids if gold[i]], [i for i in gids if not gold[i]]
        rng.shuffle(pos)
        rng.shuffle(neg)
        folds = [pos[k::FOLDS] + neg[k::FOLDS] for k in range(FOLDS)]
        n_calls = 0
        for k in range(FOLDS):
            test = set(folds[k])
            iso = fit([i for i in gids if i not in test])
            for i in test:
                p = decide(i, iso)
                cv[i].append(p.keep)
                n_calls += p.llm
        calls_cv.append(n_calls)
    calls = sum(p.llm for p in preds.values())
    cost = sum(p.cost for p in preds.values())
    llm_sec = sum(ans[i].get("sec", 0) for i in ids if preds[i].llm and i in ans) / max(len(ids), 1)
    return Variant(f"V5-{j.slug}[{lo:.2f},{hi:.2f}]", f"캐스케이드: 리랭커 → isotonic 보정 → p∈({lo:.2f},{hi:.2f})만 {j.model_id}",
                   "확실한 쪽은 리랭커가, 애매한 중간대만 LLM이 정의를 읽고 판정한다(UCCI, 112 8.4). 호출 수를 중간대로 제한",
                   preds, tuned=f"isotonic(dev), LLM {calls}건(교차 검증 평균 {sum(calls_cv) / len(calls_cv):.0f}건)", cv=cv,
                   sec_per_item=b.timings.get("rr_crit_pair", 0) * 13 + llm_sec, llm_calls=calls, cost=cost)


# ---------- 채점 ----------
def mcnemar(base: dict[int, bool], other: dict[int, bool], gold: dict[int, bool]) -> tuple[int, int, float]:
    """(기준만 맞음 b, 변형만 맞음 c, 양측 정확 이항 p)."""
    bb = sum(1 for i in gold if base[i] == gold[i] and other[i] != gold[i])
    cc = sum(1 for i in gold if base[i] != gold[i] and other[i] == gold[i])
    n = bb + cc
    if n == 0:
        return bb, cc, 1.0
    k = min(bb, cc)
    p = sum(math.comb(n, x) for x in range(k + 1)) / 2 ** n * 2
    return bb, cc, min(1.0, p)


def cv_metrics(v: Variant, gold: dict[int, bool]) -> dict[str, float] | None:
    if not v.cv:
        return None
    ps, rs, fs = [], [], []
    for rep in range(CV_REPEATS):
        m = metrics([(gold[i], v.cv[i][rep]) for i in v.cv])
        ps.append(m["precision"] or 0)
        rs.append(m["recall"] or 0)
        fs.append(m["f1"] or 0)
    return {"precision": sum(ps) / len(ps), "recall": sum(rs) / len(rs), "f1": sum(fs) / len(fs)}


def _f(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


def _ci(ci: tuple[float, float] | None) -> str:
    return "" if ci is None else f" [{ci[0]:.2f}, {ci[1]:.2f}]"


def render(V: list[Variant], b: Bench, gold: dict[int, bool], gold_path: Path | None, today: str) -> str:
    items = b.items
    recs = {r["id"]: r for r in items}
    gids = [r["id"] for r in items if r["id"] in gold]
    base = {i: V[0].preds[i].keep for i in gids}
    L = [f"# 관련성 판정 재생 벤치 ({today})", "",
         f"- 정답: `{gold_path}` {len(gids)}건(k {sum(gold[i] for i in gids)} · d {sum(not gold[i] for i in gids)})"
         if gold_path else "- 정답 없음: 판정 수만",
         f"- 대상: dev 스냅숏 {len(items)}건(층화 표본: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(r['stratum'] for r in items).items()))
         + "). 전체 수치는 실제 비율과 다르다. 랜덤 층만 수치를 따로 적는다",
         "- 채점 대상: 그 글이 요약 단계로 넘어가는가(keep). V0만 운영 그대로(판정 행 없는 글 = drop)",
         "- 'cv' 열: 문턱을 고르는 변형은 5겹 교차 검증(층별 섞기 5회 평균)으로 다시 잰 값. dev 열은 같은 dev로 고른 낙관적 값",
         "- McNemar: V0 대비 쌍 비교(b = V0만 맞음, c = 변형만 맞음, 양측 정확 이항 p)", ""]
    if not gold:
        L += ["| 변형 | keep | drop |", "|---|---|---|"]
        for v in V:
            k = sum(p.keep for p in v.preds.values())
            L.append(f"| {v.key} | {k} | {len(v.preds) - k} |")
        return "\n".join(L) + "\n"
    L += ["## 요약 (dev 전체)", "",
          "| 변형 | 정밀도 [95%] | 재현율 [95%] | F1 | cv 정밀도 | cv 재현율 | cv F1 | McNemar b/c p | 건당 초 | LLM 호출 | 비용 $ |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for v in V:
        m = metrics([(gold[i], v.preds[i].keep) for i in gids])
        cm = cv_metrics(v, gold)
        bb, cc, p = mcnemar(base, {i: v.preds[i].keep for i in gids}, gold)
        L.append(f"| {v.key} | {_f(m['precision'])}{_ci(m['precision_ci'])} | {_f(m['recall'])}{_ci(m['recall_ci'])} | "
                 f"{_f(m['f1'])} | {_f(cm and cm['precision'])} | {_f(cm and cm['recall'])} | {_f(cm and cm['f1'])} | "
                 f"{bb}/{cc} {p:.3f} | {'-' if v.sec_per_item is None else f'{v.sec_per_item:.3f}'} | {v.llm_calls} | {v.cost:.4f} |")
    L += ["", "## 랜덤 층만", "", "| 변형 | n | 정밀도 [95%] | 재현율 [95%] | F1 |", "|---|---|---|---|---|"]
    rid = [i for i in gids if recs[i]["stratum"] == "random"]
    for v in V:
        m = metrics([(gold[i], v.preds[i].keep) for i in rid])
        L.append(f"| {v.key} | {m['n']} | {_f(m['precision'])}{_ci(m['precision_ci'])} | {_f(m['recall'])}{_ci(m['recall_ci'])} | {_f(m['f1'])} |")
    L += ["", "## 변형별 근거와 문턱", "", "| 변형 | 구성 | 왜 나아질 것이라 보는가 | dev에서 고른 값 |", "|---|---|---|---|"]
    for v in V:
        L.append(f"| {v.key} | {v.title} | {v.why} | {v.tuned or '-'} |")
    for dim, get in (("층", lambda r: r["stratum"]), ("소스", lambda r: r["source"]), ("언어", lambda r: r["lang"])):
        groups = sorted({get(recs[i]) for i in gids})
        L += ["", f"## {dim}별 F1 (정밀도/재현율)", "", "| 변형 | " + " | ".join(f"{g} (n)" for g in groups) + " |",
              "|---|" + "---|" * len(groups)]
        for v in V:
            cells = []
            for g in groups:
                sel = [i for i in gids if get(recs[i]) == g]
                m = metrics([(gold[i], v.preds[i].keep) for i in sel])
                cells.append(f"{_f(m['f1'])} ({_f(m['precision'])}/{_f(m['recall'])}, {len(sel)})")
            L.append(f"| {v.key} | " + " | ".join(cells) + " |")
    return "\n".join(L) + "\n"


def errors_table(v: Variant, b: Bench, gold: dict[int, bool], limit: int = 80) -> str:
    recs = {r["id"]: r for r in b.items}
    rows = [(("FP" if v.preds[i].keep else "FN"), i) for i in gold if i in v.preds and v.preds[i].keep != gold[i]]
    L = [f"## 남은 오답: {v.key} ({len(rows)}건)", "", "| 종류 | id | 소스 | 층 | 제목 | 판정 근거 |", "|---|---|---|---|---|---|"]
    for kind, i in sorted(rows)[:limit]:
        r, p = recs[i], v.preds[i]
        basis = f"{p.reason} {'' if p.score is None else f'{p.score:.3f}'}".strip()
        cells = [kind, i, r["source"], r["stratum"], r["title"][:70], basis[:80]]
        L.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None, out: Any = sys.stdout) -> int:
    ap = argparse.ArgumentParser(description="관련성 판정 재생 벤치")
    ap.add_argument("--gold", type=Path, default=None, help="정답 파일(합의 majority / gold label / 사람 label)")
    ap.add_argument("--data", type=Path, default=DATA, help="snapshots/·labels/·criteria/가 있는 폴더(읽기만)")
    ap.add_argument("--criteria", type=Path, default=None, help="기본 <data>/criteria/relevance_v1.md")
    ap.add_argument("--split", default="dev")
    ap.add_argument("--cache", type=Path, default=CACHE)
    ap.add_argument("--llm", default="", help="중간대 LLM: claude,qwen (비우면 V5 생략)")
    ap.add_argument("--no-reps", dest="reps", action="store_false", help="키워드 표현 절(별칭·이름만·자동 확장)을 건너뛴다")
    ap.add_argument("--errors", default="", help="오답 표를 붙일 변형(쉼표)")
    ap.add_argument("--out", type=Path, default=None, help="리포트(기본 reports/eval/relevance_bench_<날짜>.md)")
    a = ap.parse_args(argv)
    if a.split == "test":
        print("test는 메인이 마지막에 한 번 돌린다(121 0장). 레인에서는 dev만", file=out)
    items, snap = load_items(a.data, a.split)
    gold = load_gold(a.gold) if a.gold else {}
    gold = {i: g for i, g in gold.items() if i in {r["id"] for r in items}}
    b = Bench(items, snap, Cache(a.cache), a.criteria or a.data / "criteria" / "relevance_v1.md")
    V = run_variants(b, gold, [x for x in a.llm.split(",") if x])
    today = datetime.now(KST).date().isoformat()
    report = render(V, b, gold, a.gold, today)
    if gold and a.reps:
        from . import relevance_bench_reps as reps

        table, rows, extra = reps.rep_section(b, gold, [x for x in a.llm.split(",") if x])
        report += ("\n## 키워드 표현 × 판정 방식(별칭·이름만·자동 확장, 121 R 추가 질문)\n\n"
                   "- 표현: human = 사람 정의 + 별칭(지금 + 보강) / human_noalias = 사람 정의, 별칭 그물 없음 / "
                   "reduced = 사람 정의 + 별칭 2개 / name = 이름만 / auto1·auto2 = 이름 + Claude 자동 확장(2회 생성)\n"
                   "- LLM 프롬프트의 판정 순서·drop 유형 표는 모든 표현이 같다(시스템 공통 규칙). 키워드 표 자리만 표현대로 바뀐다\n"
                   "- 캐스케이드 문턱 t: 양성의 97%가 LLM까지 가는 가장 높은 임베딩 문턱(교차 검증). '하루 추가 분'은 하루 약 59건, "
                   "LLM 4개 동시 기준 추정\n\n" + table + "\n"
                   + reps.alias_analysis(b, gold, extra) + "\n" + reps.wrong_alias(b, gold, extra) + "\n"
                   + reps.stability(b, gold, extra))
        for r in rows:
            cv = r.cv or {}
            print(f"{r.rep:<14} {r.judge:<34} P={_f(r.dev['precision'])} R={_f(r.dev['recall'])} "
                  f"cvP={_f(cv.get('precision'))} cvR={_f(cv.get('recall'))} calls={r.calls_dev} {r.note}", file=out)
    for k in [x for x in a.errors.split(",") if x]:
        v = next((v for v in V if v.key == k), None)
        if v and gold:
            report += "\n" + errors_table(v, b, gold)
    path = a.out or REPORTS / f"relevance_bench_{today}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report, encoding="utf-8")
    for v in V:
        if gold:
            m = metrics([(gold[i], v.preds[i].keep) for i in gold])
            cm = cv_metrics(v, gold)
            print(f"{v.key:<22} P={_f(m['precision'])} R={_f(m['recall'])} F1={_f(m['f1'])}"
                  + (f"  cv P={cm['precision']:.3f} R={cm['recall']:.3f} F1={cm['f1']:.3f}" if cm else "")
                  + (f"  [{v.tuned}]" if v.tuned else ""), file=out)
        else:
            print(f"{v.key:<22} keep {sum(p.keep for p in v.preds.values())}/{len(v.preds)}", file=out)
    print(f"리포트: {path}", file=out)
    print("시간(건당 초): " + ", ".join(f"{k} {v:.4f}" for k, v in sorted(b.timings.items())), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
