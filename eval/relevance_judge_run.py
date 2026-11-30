"""relevance_judge 역할을 스냅숏 글에 돌린다(로컬 추론 없이: 그물 점수는 스냅숏에 저장된 임베딩 점수 score_v0를 쓴다).

    uv run python -m eval.relevance_judge_run run --name base --items dev --shards 4          # 역할 md 그대로
    uv run python -m eval.relevance_judge_run run --name v2 --role eval/fixtures/relevance_judge/v2.md --items all
    uv run python -m eval.relevance_judge_run run --name auto1 --defs eval/fixtures/keyword_expand/run1.json
    uv run python -m eval.relevance_judge_run score --name base --gold <gold.csv>

- 그물 = 보강 별칭(꼬리 문구 제거) 키워드 통과 ∨ score_v0 ≥ gate_above. 판정 행이 없던 글(score_v0 없음)은 키워드 그물만
  (운영에서 lookback을 켜면 임베딩 점수도 생긴다. 그만큼 여기서는 그물이 좁다)
- 운영 경로와 같은 입력 조립(relevance_v2.judge_input, judge_defs)과 역할 실행(core.role.run). 묶음(shard)마다 별도 프로세스·임시 DB
- 결과: --out(기본 /tmp/trendsit_relevance_judge)/<name>/shard<k>.jsonl. 이미 있는 글은 다시 부르지 않는다(이어 하기)
- OpenRouter 키는 묶음 시작 때 공용 장부 policy로 고르고, 끝나면 실제 사용액을 더한다
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from trendsit.core import config
from trendsit.filter import relevance_v2 as rv2

from .relevance_bench import DATA, Ledger, load_gold, load_items
from .score_relevance import metrics

OUT = Path("/tmp/trendsit_relevance_judge")


class Row(dict):
    """judge_input이 sqlite Row처럼 읽는 칸."""


def as_row(r: dict[str, Any]) -> Row:
    return Row(id=r["id"], title=r["title"], summary_feed=r["summary_feed"], body=r["text_head"], url=r["url"],
               published_at=r["published_at"], day=r["day"], source_id=r["source"], channel=r["channel"])


def defs_override(cfg: Any, path: Path | None, kw: Any) -> list[Any]:
    """정의 바꿔 끼우기: 자동 확장 json(keywords.<id>.definition/include/exclude) 또는 {id: {text, not}}."""
    from trendsit.core.artifacts_text import KeywordDef

    if path is None:
        return rv2.judge_defs(cfg, kw)
    data = json.loads(path.read_text(encoding="utf-8"))
    data = data.get("keywords", data)
    out = []
    for k in kw.keywords:
        d = data[k.id]
        text = d.get("text") or f"{d['definition']}. 해당하는 글: {d['include']}"
        out.append(KeywordDef(id=k.id, name=k.canonical, definition=text, exclude=d.get("not", d.get("exclude", ""))))
    return out


def run_shard(a: argparse.Namespace) -> int:
    from trendsit.core.artifacts_text import RelevanceVerdict
    from trendsit.core.context import open_ctx
    from trendsit.core.role import RoleFailed, load_role, run
    from trendsit.core.trace import Tracer

    items, snap = load_items(a.data)
    recs = list(snap.values()) if a.items == "all" else items
    recs = [r for i, r in enumerate(sorted(recs, key=lambda r: r["id"])) if i % a.shards == a.shard]
    cfg = config.load("filter.yaml")
    v2 = cfg.relevance_v2
    kw = rv2.keywords_with_aliases(config.load("keywords.yaml"), v2.extra_aliases)
    defs = defs_override(cfg, a.defs, kw)
    out_dir = a.out / a.name
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"shard{a.shard}.jsonl"
    done = {json.loads(ln)["id"] for ln in path.read_text().splitlines() if ln.strip()} if path.exists() else set()
    work = out_dir / f"work{a.shard}"
    ledger = Ledger()
    env = ledger.key_env(reserve=0.1)
    os.environ["OPENROUTER_API_KEY"] = config.get_secret(env) or ""  # 운영 클라이언트는 이 이름만 읽는다
    ctx = open_ctx(None, spec="S2", data_dir=work)
    ctx.tracer = Tracer(ctx.db, "relevance_judge_run", "S2", a.name)
    role = load_role(a.role or "relevance_judge", ctx.models)
    before = ctx.budget.session_cost
    with path.open("a", encoding="utf-8") as f:
        for r in recs:
            if r["id"] in done:
                continue
            row = as_row(r)
            st = rv2.keyword_status(row, kw, v2.strip_patterns)
            score = r["score_v0"]
            gate = st[0] == "pass" or (score is not None and score >= a.gate_above)
            rec: dict[str, Any] = {"id": r["id"], "gate": gate, "kw": st[0], "score": score}
            if gate:
                inp = rv2.judge_input(row, defs, v2.judge_body_chars)
                try:
                    v = run(role, inp, ctx)
                except RoleFailed as e:
                    v = RelevanceVerdict.fallback(str(e)[:80], None)  # type: ignore[arg-type]
                rec |= {"label": v.label, "grade": getattr(v, "grade", None), "keyword_ids": v.keyword_ids,
                        "drop_types": v.drop_types, "reason": v.reason, "unsure": v.unsure}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
    ledger.add(env, round(ctx.budget.session_cost - before, 6))
    print(f"shard {a.shard}: ${ctx.budget.session_cost - before:.4f}", file=sys.stderr)
    return 0


def load(name: str, out: Path = OUT) -> dict[int, dict[str, Any]]:
    res = {}
    for p in sorted((out / name).glob("shard*.jsonl")):
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                res[r["id"]] = r
    return res


def keep_of(r: dict[str, Any]) -> bool:
    return bool(r["gate"] and r.get("label") == "keep")


def score_cmd(a: argparse.Namespace) -> int:
    gold = load_gold(a.gold)
    res = load(a.name, a.out)
    ids = [i for i in gold if i in res]
    m = metrics([(gold[i], keep_of(res[i])) for i in ids])
    calls = sum(res[i]["gate"] for i in ids)
    print(f"{a.name}: n={m['n']} P={m['precision']:.3f} R={m['recall']:.3f} F1={m['f1']:.3f} "
          f"TP {m['tp']} FP {m['fp']} FN {m['fn']} TN {m['tn']}, LLM {calls}건")
    if a.errors:
        items, snap = load_items(a.data)
        for i in sorted(ids, key=lambda i: (gold[i], i)):
            if keep_of(res[i]) != gold[i]:
                r = res[i]
                print(f"  {'FN' if gold[i] else 'FP'} {i} {snap[i]['source']} {r.get('grade') or ''} "
                      f"{r.get('reason', 'gate 밖')[:70]} | {snap[i]['title'][:60]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="relevance_judge 역할 일괄 실행·채점")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--name", required=True)
    r.add_argument("--role", default=None, help="역할 md 경로(기본 roles/relevance_judge.md)")
    r.add_argument("--defs", type=Path, default=None, help="키워드 정의 바꿔 끼우기(json)")
    r.add_argument("--items", default="dev", choices=["dev", "all"], help="dev 200건 또는 스냅숏 전체(W45~W46)")
    r.add_argument("--gate-above", type=float, default=None)
    r.add_argument("--shards", type=int, default=4)
    r.add_argument("--shard", type=int, default=None, help="(내부) 이 묶음만")
    r.add_argument("--data", type=Path, default=DATA)
    r.add_argument("--out", type=Path, default=OUT)
    s = sub.add_parser("score")
    s.add_argument("--name", required=True)
    s.add_argument("--gold", type=Path, required=True)
    s.add_argument("--errors", action="store_true")
    s.add_argument("--data", type=Path, default=DATA)
    s.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    if a.cmd == "score":
        return score_cmd(a)
    if a.gate_above is None:
        a.gate_above = config.load("filter.yaml").relevance_v2.gate_above
    if a.shard is not None:
        return run_shard(a)
    base = [sys.executable, "-m", "eval.relevance_judge_run", "run", "--name", a.name, "--items", a.items,
            "--gate-above", str(a.gate_above), "--shards", str(a.shards), "--data", str(a.data), "--out", str(a.out)]
    base += ["--role", a.role] if a.role else []
    base += ["--defs", str(a.defs)] if a.defs else []
    procs = [subprocess.Popen([*base, "--shard", str(k)]) for k in range(a.shards)]
    return max(p.wait() for p in procs)


if __name__ == "__main__":
    sys.exit(main())
