"""권고 구성을 운영 코드 그대로(run_filter + relevance_judge 역할 + 운영 모델) dev 스냅숏에 돌려 채점한다(기획 121 R 채택 후보 확인).

    uv run python -m eval.relevance_prod_check --gold ~/Claude/projects/trendsit/eval/labels/relevance_v1_dev.gold.csv

- 임시 DB(/tmp)에 dev 200건(제목·요약·본문 앞 2,000자·저장된 키워드 판정)을 넣고 filter.yaml에 enabled·judge를 켠 사본으로
  run_filter를 부른다. 실제 DB·실행 폴더는 건드리지 않는다
- OpenRouter 키는 공용 장부 policy로 이 묶음(약 200회, $0.1 안팎) 전에 한 번 고르고, 끝나면 실제 사용액을 장부에 더한다
- --judge off면 LLM 없이 규칙(그물 → 두 문턱)만
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from trendsit.core import config
from trendsit.core.db import DB

from .relevance_bench import DATA, Ledger, load_gold, load_items
from .relevance_bench import LEDGER as LEDGER_PATH
from .score_relevance import metrics


def build_db(path: Path, items: list[dict[str, Any]]) -> DB:
    db = DB(path)
    for r in items:
        db.conn.execute(
            "INSERT INTO items(id, source_id, channel, kind, external_id, url, title, published_at, day, week, summary_feed, "
            "filter_status, filter_reason, score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["id"], r["source"], r["channel"], "x", f"e{r['id']}", r["url"], r["title"], r["published_at"], r["day"],
             r["week"], r["summary_feed"], r["keyword_status"], r["keyword_reason"] or None, 0))
        db.conn.execute("INSERT INTO item_texts(item_id, text) VALUES (?, ?)", (r["id"], r["text_head"]))
    db.conn.commit()
    return db


def main(argv: list[str] | None = None, out: Any = sys.stdout) -> int:
    ap = argparse.ArgumentParser(description="권고 구성 운영 경로 확인")
    ap.add_argument("--gold", type=Path, required=True)
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--judge", default="on", choices=["on", "off"])
    ap.add_argument("--gate-above", type=float, default=None)
    ap.add_argument("--work", type=Path, default=None, help="임시 폴더(기본 새 /tmp 폴더)")
    ap.add_argument("--limit", type=int, default=None, help="앞 n건만(재실행 일관성 확인용)")
    ap.add_argument("--compare", type=Path, default=None, help="이전 작업 폴더의 trendsit.db와 판정 뒤집힘 비교")
    ap.add_argument("--split", default="dev", choices=["dev", "test"], help="test는 메인 지시로 한 번만")
    ap.add_argument("--key", default="policy", choices=["policy", "main"], help="main = 주 키 고정(장부 상한은 그대로 확인)")
    ap.add_argument("--max-usd", type=float, default=1.0, help="예상액(글 수 × 건당 상한 $0.001)이 넘으면 멈춤")
    a = ap.parse_args(argv)
    items, _ = load_items(a.data, a.split)
    items = items[:a.limit] if a.limit else items
    gold = {i: g for i, g in load_gold(a.gold).items() if i in {r["id"] for r in items}}
    work = a.work or Path(tempfile.mkdtemp(prefix="relevance_prod_"))
    work.mkdir(parents=True, exist_ok=True)
    db = build_db(work / "trendsit.db", items)
    cfg = config.load("filter.yaml")
    upd: dict[str, Any] = {"enabled": True, "judge": a.judge == "on"}
    if a.gate_above is not None:
        upd["gate_above"] = a.gate_above
    cfg = cfg.model_copy(update={"relevance_v2": cfg.relevance_v2.model_copy(update=upd)})
    ctx = None
    ledger, env = Ledger(), None
    if a.judge == "on":
        from trendsit.core.context import open_ctx

        est = len(items) * 0.001  # 건당 실측 $0.0004, 그물을 모두 지난다고 보고 넉넉히
        print(f"예상 상한 ${est:.3f}(글 {len(items)}건 × $0.001)", file=out)
        if est > a.max_usd:
            print(f"예상액이 ${a.max_usd}를 넘어 멈춤", file=out)
            return 2
        env = ledger.key_env(reserve=0.2)
        if a.key == "main":
            d = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
            cap = float(((d.get("policy") or {}).get("caps") or {}).get("main", 5.0))
            if d["main_usd"] + est > cap:
                print(f"주 키 누적 ${d['main_usd']:.2f} + 예상 ${est:.2f}가 상한 ${cap}를 넘어 멈춤", file=out)
                return 2
            env = "OPENROUTER_API_KEY"
        os.environ["OPENROUTER_API_KEY"] = config.get_secret(env) or ""  # 운영 클라이언트는 이 이름만 읽는다
        ctx = open_ctx(None, spec="S2", data_dir=work, no_cache=True)
        ctx.db = db
        from trendsit.core.trace import Tracer

        ctx.tracer = Tracer(db, "filter", "S2", "relevance_prod_check")
    from trendsit.filter.embed import make_embedder, run_filter

    t0 = time.monotonic()
    res = run_filter(db, cfg, make_embedder("real", cfg), "check", keywords=config.load("keywords.yaml"), ctx=ctx)
    sec = time.monotonic() - t0
    if ctx is not None and env:
        ledger.add(env, res.judge.get("cost_usd", 0.0))
    dec = {r[0]: (r[1], r[2]) for r in db.conn.execute("SELECT item_id, decision, reason FROM item_relevance")}
    m = metrics([(gold[i], dec[i][0] == "keep") for i in gold if i in dec])
    base = {r["id"]: r["decision_v0"] == "keep" for r in items}  # 기준선 = 운영 그대로(판정 행 없는 글 drop)
    mb = metrics([(gold[i], base[i]) for i in gold])
    from .relevance_bench import mcnemar

    bb, cc, p = mcnemar(base, {i: dec[i][0] == "keep" for i in gold}, gold)
    ci = lambda x: f"[{x[0]:.2f}, {x[1]:.2f}]" if x else ""  # noqa: E731
    print(f"기준선 V0({a.split}): P={mb['precision']:.3f} {ci(mb['precision_ci'])} R={mb['recall']:.3f} "
          f"{ci(mb['recall_ci'])} F1={mb['f1']:.3f} TP {mb['tp']} FP {mb['fp']} FN {mb['fn']} TN {mb['tn']}", file=out)
    print(f"구간: 권고 P {ci(m['precision_ci'])} R {ci(m['recall_ci'])} / McNemar V0만 맞음 {bb}, 권고만 맞음 {cc}, p={p:.2g}",
          file=out)
    print(res.summary(), file=out)
    print(f"권고 구성(운영 경로, judge {a.judge}, gate_above {cfg.relevance_v2.gate_above}): n={m['n']} "
          f"P={m['precision']:.3f} R={m['recall']:.3f} F1={m['f1']:.3f} TP {m['tp']} FP {m['fp']} FN {m['fn']} TN {m['tn']}, "
          f"{sec:.0f}초(임베딩 포함, LLM 직렬)", file=out)
    errs = [(("FP" if dec[i][0] == "keep" else "FN"), i, dec[i][1]) for i in gold if i in dec and (dec[i][0] == "keep") != gold[i]]
    recs = {r["id"]: r for r in items}
    for kind, i, why in sorted(errs):
        print(f"  {kind} {i} {recs[i]['source']} {why} | {recs[i]['title'][:70]}", file=out)
    if a.compare:
        import sqlite3

        old = dict(sqlite3.connect(a.compare / "trendsit.db").execute("SELECT item_id, decision FROM item_relevance"))
        both = [i for i in dec if i in old and dec[i][1] != "below_gate"]
        flips = [i for i in both if old[i] != dec[i][0]]
        print(f"재실행 뒤집힘: LLM 판정 {len(both)}건 중 {len(flips)}건 {flips}", file=out)
    print(f"작업 폴더: {work}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
