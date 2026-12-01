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


def rescreen_stage(db: Any, week: str, run_id: str) -> dict[str, Any]:
    """무료: 새로 쓴 토픽의 첫 작성 출력(topic_pages round 1 raw_json)에서 figures·glance를 다시 가져와 지금 검사 규칙으로 다시 거른다.
    검사 규칙을 고친 뒤 돈을 다시 쓰지 않고 다시 적용하는 경로(12/2 V1에 근거 원문 허용). 절은 제목이 같은 것끼리 맞춘다."""
    from ..core import config
    from ..core.artifacts_brief import TopicPage
    from ..core.artifacts_figures import Figure, GlanceLine
    from . import figures
    from .evidence import cap_pack, pack_index, week_evidence

    info = json.loads(db.conn.execute("SELECT summary_json FROM runs WHERE id=?", (run_id,)).fetchone()[0])["reselect"]
    cfg = config.load("brief.yaml")
    ev = week_evidence(db, week)
    out = {}
    for tid in info["new"]:
        raw = db.conn.execute("SELECT raw_json FROM topic_pages WHERE run_id=? AND topic_id=? AND round=1", (run_id, tid)).fetchone()
        last = db.conn.execute("SELECT round, page_json FROM topic_pages WHERE run_id=? AND topic_id=? ORDER BY round DESC LIMIT 1",
                               (run_id, tid)).fetchone()
        if not raw or not raw["raw_json"] or not last:
            continue
        r = json.loads(raw["raw_json"])
        page = TopicPage.model_validate_json(last["page_json"])
        figs = {s.get("heading"): s.get("figures") or [] for s in r.get("sections", [])}
        secs = [s.model_copy(update={"figures": [Figure.model_validate(f) for f in figs.get(s.heading, [])]}) for s in page.sections]
        page = page.model_copy(update={"sections": secs, "glance": [GlanceLine.model_validate(g) for g in r.get("glance") or []]})
        kept, _ = cap_pack([ev.members[k] for k in info["new_members"][tid] if k in ev.members], cfg.evidence.max_tokens_per_topic)
        page, dropped = figures.screen(page, cfg.write.figures.page_max, cfg.write.figures.glance_max, pack_index(kept))
        with db.conn:
            db.conn.execute("UPDATE topic_pages SET page_json=? WHERE run_id=? AND topic_id=? AND round=?",
                            (page.model_dump_json(), run_id, tid, last["round"]))
        out[tid] = {"figures": sum(len(s.figures) for s in page.sections), "glance": len(page.glance), "dropped": dropped,
                    "raw_figures": sum(len(v) for v in figs.values()), "raw_glance": len(r.get("glance") or [])}
    return out


def embed_stage(db: Any, run_id: str, embedder: Any) -> int:
    """새로 쓴 토픽의 과거 대조용 임베딩(제목 + 요약, pipeline.save_topic_embeddings와 같은 값). 로컬 모델 시간대에만.
    이미 임베딩이 있는 토픽(옮겨 온 기존 토픽)은 건너뛴다."""
    from types import SimpleNamespace

    from ..core.artifacts_brief import TopicPage
    from .pipeline import save_topic_embeddings

    rows = db.conn.execute(
        "SELECT t.topic_id, t.status, (SELECT page_json FROM topic_pages p WHERE p.run_id=t.run_id AND p.topic_id=t.topic_id "
        "ORDER BY round DESC LIMIT 1) AS page_json FROM topics t WHERE t.run_id=? AND t.status IN ('passed','checked') AND NOT EXISTS "
        "(SELECT 1 FROM topic_embeddings e WHERE e.run_id=t.run_id AND e.topic_id=t.topic_id)", (run_id,)).fetchall()
    res = [SimpleNamespace(status=r["status"], page=TopicPage.model_validate_json(r["page_json"]),
                           topic=SimpleNamespace(topic_id=r["topic_id"])) for r in rows if r["page_json"]]
    save_topic_embeddings(db, run_id, embedder, res)  # type: ignore[arg-type]
    return len(res)
