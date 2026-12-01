"""다시 고르기의 유료 단계(brief/reselect.py 3·4): 편집장 1회, 새 토픽만 작성 ⇄ 검수. 현재판(weeks.current_run_id)은 바꾸지 않는다."""

from __future__ import annotations

import json
from typing import Any

from ..core.context import Ctx
from ..core.trace import Tracer
from . import reselect as rs
from . import select as sel


def select_stage(ctx: Ctx, st: rs.WeekState, rows: list[rs.Row]) -> dict[str, Any]:
    """위 후보를 편집장에 넣어 고르고, 이 run(ctx.tracer)에 계획·토픽을 저장한다. 기존 토픽과 겹치면 기존 글을 옮긴다(기존 id)."""
    from ..core import config

    db, tr = ctx.db, ctx.tracer
    assert tr is not None
    cfg = config.load("brief.yaml")
    cands, ev = rs.candidates(db, st, rows, cfg.select.max_candidates)
    with db.conn:
        db.conn.execute("UPDATE runs SET week=? WHERE id=?", (st.week, tr.run_id))
    sres = sel.select(ctx, cands, ev, cfg, [r["name"] for r in db.conn.execute("SELECT name FROM sources") if r["name"]])
    old_ids = {t["topic_id"] for t in st.topics}
    mapped, unpicked = rs.overlap(sres.topics, st)
    olds = {t["topic_id"]: set(t["cluster_ids"]) for t in st.topics}
    new = []
    for a in sres.topics:
        if a.topic_id not in mapped and a.topic_id in old_ids:  # 슬러그만 같고 다른 이야기: 기존 주소와 겹치지 않게
            a.topic_id += "-r"
        if a.topic_id not in mapped:
            new.append(a)
    notes = {a.topic_id: rs.reuse_note(a, olds[mapped[a.topic_id]]) for a in sres.topics if a.topic_id in mapped}
    sel.save_plan(db, tr.run_id, st.week, sres.source, sres.plan.model_dump_json() if sres.plan else "{}", new)
    with db.conn:
        for a in sres.topics:
            if a.topic_id in mapped:
                rs.copy_topic(db, st.run_id, tr.run_id, mapped[a.topic_id], rank=a.rank, lead=int(a.lead), hidden=0)
    info = {"plan_run": tr.run_id, "source": sres.source, "candidates": [c.cluster_id for c in cands],
            "picked": [{"topic_id": mapped.get(a.topic_id, a.topic_id), "rank": a.rank, "cluster_ids": a.cluster_ids,
                        "angle": a.angle, "relation": a.relation_type} for a in sres.topics],
            "reused": mapped, "reuse_notes": notes, "new": [a.topic_id for a in new], "unpicked_old": unpicked,
            "new_members": {a.topic_id: a.members for a in new}, "errors_by_try": sres.errors_by_try,
            "decisions": [d.model_dump() for d in sres.plan.decisions] if sres.plan else []}
    with db.conn:
        db.conn.execute("UPDATE runs SET summary_json=? WHERE id=?", (json.dumps(
            {"cluster_run": st.cluster_run, "reselect": info}, ensure_ascii=False), tr.run_id))
    return info


def _bind(ctx: Ctx, run_id: str) -> None:
    """이미 있는 run에 걸음을 이어 쌓는 Tracer(새 runs 행을 만들지 않음)."""
    tr = Tracer.__new__(Tracer)
    tr.db, tr.run_id = ctx.db, run_id
    ctx.tracer = tr


def _applied(db: Any, run_id: str, info: dict[str, Any]) -> list[sel.Applied]:
    rows = db.conn.execute("SELECT * FROM topics WHERE run_id=? AND status='selected' ORDER BY rank", (run_id,)).fetchall()
    return [sel.Applied(r["topic_id"], r["rank"], bool(r["lead"]), json.loads(r["cluster_ids_json"]),
                        info["new_members"][r["topic_id"]], r["relation_type"], r["relation_topic_id"], r["relation_label"] or "",
                        r["angle"] or "") for r in rows]


def write_stage(ctx: Ctx, week: str, run_id: str, max_usd: float) -> dict[str, Any]:
    """select run의 새 토픽(status selected)만 쓴다. 토픽 하나 끝날 때마다 평균 비용으로 남은 토픽을 어림해 max_usd를 넘으면 멈춤."""
    from ..core import config
    from . import aliases as al
    from . import pipeline
    from . import write as wr
    from .evidence import week_evidence

    db = ctx.db
    info = json.loads(db.conn.execute("SELECT summary_json FROM runs WHERE id=?", (run_id,)).fetchone()[0])["reselect"]
    _bind(ctx, run_id)
    cfg = config.load("brief.yaml")
    ev = week_evidence(db, week)
    table = al.decided_table(db, list(ev.members.values()), cfg)
    todo = _applied(db, run_id, info)
    out: dict[str, Any] = {"run": run_id, "topics": [], "stopped": None}
    spent = 0.0
    for k, t in enumerate(todo):
        if k and spent / k * (k + 1) > max_usd:
            out["stopped"] = f"예상 ${spent / k * (k + 1):.3f} > 상한 ${max_usd}: {len(todo) - k}개 남김"
            break
        before = ctx.budget.session_cost
        res = wr.write_topic(ctx, t, ev.members, table, cfg)
        wr.save(db, res, run_id)
        pipeline._log_topic(ctx.tracer, t, res)
        spent += ctx.budget.session_cost - before
        p = res.page
        out["topics"].append({"topic_id": t.topic_id, "status": res.status, "round": res.final_round, "title": p.title if p else None,
                              "n_sources": res.n_sources, "cost_usd": round(ctx.budget.session_cost - before, 5),
                              "figures": sum(len(s.figures) for s in p.sections) if p else 0, "glance": len(p.glance) if p else 0,
                              "dropped_figures": res.dropped_figures, "attention": res.attention[:3], "checks": len(res.checks)})
        if ctx.stopped:
            out["stopped"] = ctx.stopped
            break
    out["cost_usd"] = round(spent, 5)
    return out
