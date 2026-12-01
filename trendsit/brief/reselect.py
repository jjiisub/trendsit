"""발행된 주를 새 순서 기준으로 다시 고르기(2026-12-02 사용자 요청, 사본 DB 실험용 → 실행 DB로 옮길 수 있게).

흐름(주 하나, 단계마다 멈출 수 있음)
1. table(무료): 그 주 묶음 후보 전부를 여섯 기준 가중합(rank.py)으로 줄 세운 위 N개 표. 지금 규칙 순위, 기존 토픽 표시
2. judge(유료, 선택): 위 묶음의 글·영상에 관련성 판정 v2(relevance_judge 역할)를 돌려, 구성원이 모두 drop인 묶음을 뺀다
3. select(유료 1회): 위 limit개를 편집장(editor_select, 운영과 같은 입력·검증)에 넣어 처음부터 고른다. 기존 토픽 정보는 주지 않는다
4. write(유료): 기존 토픽과 겹치지 않는 토픽만 작성 ⇄ 검수. 겹치는 토픽(묶음이 하나라도 같음)은 기존 글을 그대로 옮긴다
5. assemble(무료): 판 두 개를 새 run으로 만든다. only = 이번에 고른 것만(기존인데 안 뽑힌 토픽은 숨김: 주소는 살고 목록에서 빠짐),
   union = 기존 + 새로 뽑힌 것. 두 판 모두 토픽 순서는 가중합 점수(토픽 = 구성 묶음 점수의 최고값). 기존 run은 그대로라
   weeks.current_run_id만 바꾸면 되돌릴 수 있다(use).

run 종류는 reselect(실행 기록 화면의 weekly 목록에는 나오지 않음). 각 run의 summary_json에 출처 run·판·대조 결과를 남긴다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.db import DB
from . import rank
from .select import Applied, Candidate

PLAN_B = {"relevance": 25, "sources": 20, "articles": 25, "interest": 20, "recency": 5, "priority": 5}
COPY_TABLES = (("topic_pages", "topic_id, round, page_json, raw_json, step_id"),
               ("verdicts", "topic_id, round, checker, status, issues_json, autofix_json, step_id"),
               ("topic_evidence", "topic_id, evidence_id, member, field, idx"),
               ("topic_embeddings", "topic_id, model, dim, vec, text_hash"))
TOPIC_COLS = ("topic_id, week, cluster_ids_json, rank, lead, relation_type, relation_topic_id, status, final_round, title, "
              "summary, angle, relation_label, checks_json, hidden")


@dataclass
class WeekState:
    week: str
    run_id: str  # 지금 현재판(기존 토픽)
    cluster_run: str
    topics: list[dict[str, Any]]  # 기존 토픽 {topic_id, rank, title, cluster_ids}


@dataclass
class Row:
    pos: int
    f: rank.Features
    score: float
    lexi_pos: int
    topic_id: str | None
    dropped: str | None = None  # 관련성 판정 v2로 빠짐(이유)
    parts: dict[str, float] = field(default_factory=dict)


def week_state(db: DB, week: str) -> WeekState:
    w = db.conn.execute("SELECT current_run_id FROM weeks WHERE week=?", (week,)).fetchone()
    if not w or not w["current_run_id"]:
        raise ValueError(f"{week}: 현재판 run 없음")
    rid = w["current_run_id"]
    sj = json.loads(db.conn.execute("SELECT summary_json FROM runs WHERE id=?", (rid,)).fetchone()[0] or "{}")
    rows = db.conn.execute("SELECT topic_id, rank, title, cluster_ids_json, hidden FROM topics WHERE run_id=? ORDER BY rank",
                           (rid,)).fetchall()
    topics = [{"topic_id": r["topic_id"], "rank": r["rank"], "title": r["title"], "hidden": bool(r["hidden"]),
               "cluster_ids": json.loads(r["cluster_ids_json"])} for r in rows]
    return WeekState(week, rid, sj.get("source_run_cluster") or sj.get("cluster_run") or rid, topics)


def contributions(f: rank.Features, w: dict[str, int]) -> dict[str, float]:
    """가중합 점수를 기준별 몫으로(합 = 점수). 왜 밀렸는지 표에 쓴다."""
    total = sum(w.get(k, 0) for k in rank.KEYS) or 1
    return {k: round(w.get(k, 0) * getattr(f, k) / total, 4) for k in rank.KEYS}


def ranked_rows(feats: list[rank.Features], st: WeekState, w: dict[str, int], dropped: dict[int, str] | None = None) -> list[Row]:
    """가중합 순서 전체(빠진 묶음 포함, dropped에 이유). pos는 빠진 묶음을 건너뛰고 1부터."""
    dropped = dropped or {}
    lexi = {f.cluster_id: i for i, f in enumerate(rank.order(feats, "lexicographic", None), 1)}
    owner = {cid: t["topic_id"] for t in st.topics if not t["hidden"] for cid in t["cluster_ids"]}
    out, pos = [], 0
    for f in rank.order(feats, "weighted", w):
        d = dropped.get(f.cluster_id)
        pos += 0 if d else 1
        out.append(Row(0 if d else pos, f, round(rank.weighted(f, w), 4), lexi[f.cluster_id], owner.get(f.cluster_id), d,
                       contributions(f, w)))
    return out


def topic_score(cluster_ids: list[int], by: dict[int, Row]) -> float:
    """토픽 점수 = 구성 묶음 점수의 최고값(합친 토픽은 가장 강한 묶음이 대표, 편집장이 합친 근거도 그 묶음)."""
    return max((by[c].score for c in cluster_ids if c in by), default=0.0)


# ---------- 2. 관련성 판정 v2 ----------
def member_items(db: DB, cluster_ids: list[int]) -> dict[int, list[int]]:
    """묶음 → 구성원 글·영상의 items.id(글 it:<id>, 영상 vd:<video_id> → videos.item_id). 레포는 판정 대상 아님."""
    out: dict[int, list[int]] = {}
    for cid in cluster_ids:
        ids = []
        for r in db.conn.execute("SELECT member FROM cluster_items WHERE cluster_id=?", (cid,)):
            m = r["member"]
            if m.startswith("it:"):
                ids.append(int(m[3:]))
            elif m.startswith("vd:") and (v := db.conn.execute("SELECT item_id FROM videos WHERE video_id=?", (m[3:],)).fetchone()):
                ids.append(v["item_id"])
        out[cid] = ids
    return out


def judge_items(ctx: Any, item_ids: list[int]) -> dict[int, dict[str, str]]:
    """relevance_judge 역할을 글마다 1회(운영 filter와 같은 입력 조립). 그물(키워드·임베딩 문턱)은 건너뛴다: 이미 지난 필터를
    통과해 묶음에 든 글이라 넓게 묻는다. 반환 {item_id: {decision, reason}}."""
    from ..core import config
    from ..core.role import RoleFailed, load_role, run
    from ..filter import relevance_v2 as rv2

    cfg = config.load("filter.yaml")
    v2 = cfg.relevance_v2
    base_ids = [k.id for k in config.load("keywords.yaml", overlay=False).keywords]
    defs = rv2.judge_defs(cfg, rv2.keywords_with_aliases(config.load("keywords.yaml"), v2.extra_aliases, off=base_ids))
    role = load_role("relevance_judge", ctx.models)
    rows = ctx.db.conn.execute(
        "SELECT i.id, i.source_id, i.channel, i.title, i.summary_feed, i.url, i.day, i.published_at, t.text AS body "
        f"FROM items i LEFT JOIN item_texts t ON t.item_id=i.id WHERE i.id IN ({','.join('?' * len(item_ids))})", item_ids).fetchall()
    out = {}
    for r in rows:
        try:
            v = run(role, rv2.judge_input(r, defs, v2.judge_body_chars), ctx)
        except RoleFailed as e:
            out[r["id"]] = {"decision": "keep", "reason": f"judge_failed: {str(e)[:60]}"}
            continue
        out[r["id"]] = {"decision": v.label, "reason": "judge_keep" if v.label == "keep" else
                        "judge_drop:" + (v.drop_types[0] if v.drop_types else "기타")}
    return out


def dropped_clusters(members: dict[int, list[int]], verdicts: dict[int, dict[str, str]]) -> dict[int, str]:
    """구성원 판정이 모두 drop인 묶음만 뺀다(하나라도 keep이면 남김). 판정 없는 구성원은 keep으로 본다."""
    out = {}
    for cid, ids in members.items():
        ds = [verdicts.get(i, {"decision": "keep"}) for i in ids]
        if ds and all(d["decision"] == "drop" for d in ds):
            out[cid] = ", ".join(sorted({d["reason"] for d in ds}))
    return out


# ---------- 3. 편집장 ----------
def candidates(db: DB, st: WeekState, rows: list[Row], limit: int) -> tuple[list[Candidate], Any]:
    """위 limit개(빠진 묶음 제외)를 편집장 후보로. 관심 유사도는 특징 파일 값(로컬 임베딩 없이), 영상 자리 값도 그 값으로 근사."""
    from . import select as sel
    from .evidence import week_evidence

    ev = week_evidence(db, st.week)
    pool = {c.cluster_id: c for c in sel.candidate_pool(db, st.cluster_run, ev)}
    top = [r for r in rows if not r.dropped][:limit]
    out = []
    for r in top:
        c = pool[r.f.cluster_id]
        c.sim, c.rank_pos = r.f.sim, r.pos
        c.video_sim = r.f.sim if "video" in c.channels else None
        out.append(c)
    return sorted(out, key=lambda c: c.cluster_id), ev


def overlap(applied: list[Applied], st: WeekState) -> tuple[dict[str, str], list[str]]:
    """새 토픽 → 겹치는 기존 토픽(묶음이 하나라도 같으면). 반환 (새 id → 기존 id, 안 뽑힌 기존 id들).
    기존 토픽 하나가 새 토픽 둘에 걸치면 묶음이 더 많이 겹치는 쪽에만 붙인다."""
    old = {t["topic_id"]: set(t["cluster_ids"]) for t in st.topics if not t["hidden"]}
    pairs = sorted(((len(set(a.cluster_ids) & cs), a.topic_id, oid) for a in applied for oid, cs in old.items()
                    if set(a.cluster_ids) & cs), reverse=True)
    m: dict[str, str] = {}
    for _, nid, oid in pairs:
        if nid not in m and oid not in m.values():
            m[nid] = oid
    return m, [oid for oid in old if oid not in m.values()]


def reuse_note(a: Applied, old_ids: set[int]) -> str:
    new = set(a.cluster_ids)
    if new == old_ids:
        return "같은 묶음: 기존 글 재사용"
    if old_ids <= new:
        return f"묶음 {sorted(new - old_ids)} 더 합침: 기존 글 재사용(더한 묶음 근거는 빠짐)"
    return f"구성 다름(기존 {sorted(old_ids)}, 새 {sorted(new)}): 기존 글 재사용"


# ---------- 행 복사(run 사이) ----------
def copy_topic(db: DB, src: str, dst: str, topic_id: str, **override: Any) -> None:
    """topics 행 + 페이지·판정·근거 연결·임베딩을 src run에서 dst run으로(값 덮어쓰기: rank, lead, hidden …)."""
    r = dict(db.conn.execute(f"SELECT {TOPIC_COLS} FROM topics WHERE run_id=? AND topic_id=?", (src, topic_id)).fetchone())
    r |= override
    cols = TOPIC_COLS.split(", ")
    db.conn.execute(f"INSERT INTO topics(run_id, {TOPIC_COLS}) VALUES (?{',?' * len(cols)})", (dst, *[r[c] for c in cols]))
    for tbl, c in COPY_TABLES:
        db.conn.execute(f"INSERT INTO {tbl}(run_id, {c}) SELECT ?, {c} FROM {tbl} WHERE run_id=? AND topic_id=?", (dst, src, topic_id))


def assemble(db: DB, tracer_factory: Any, st: WeekState, plan_run: str, by: dict[int, Row], variant: str) -> str:
    """판 하나를 새 run으로. only = plan_run 토픽(+ 안 뽑힌 기존 토픽은 숨김), union = 기존 + plan_run의 새 토픽. 순서는 점수."""
    plan = json.loads(db.conn.execute("SELECT summary_json FROM runs WHERE id=?", (plan_run,)).fetchone()[0] or "{}")
    sel_rows = db.conn.execute("SELECT topic_id, cluster_ids_json FROM topics WHERE run_id=? AND status!='failed'", (plan_run,)).fetchall()
    picked = [(plan_run, r["topic_id"], json.loads(r["cluster_ids_json"])) for r in sel_rows]
    reused = set(plan.get("reselect", {}).get("reused", {}).values())
    olds = [(st.run_id, t["topic_id"], t["cluster_ids"]) for t in st.topics if not t["hidden"]]
    if variant == "only":
        visible, hidden = picked, [o for o in olds if o[1] not in reused]
    else:
        visible, hidden = olds + [p for p in picked if p[1] not in reused], []
    visible.sort(key=lambda x: (-topic_score(x[2], by), x[1]))
    tr = tracer_factory(f"reselect {st.week} {variant} from {plan_run}")
    with db.conn:
        for i, (src, tid, _) in enumerate(visible, 1):
            copy_topic(db, src, tr.run_id, tid, rank=i, lead=int(i == 1), hidden=0)
        for k, (src, tid, _) in enumerate(hidden, len(visible) + 1):
            copy_topic(db, src, tr.run_id, tid, rank=k, lead=0, hidden=1)
        base = json.loads(db.conn.execute("SELECT summary_json FROM runs WHERE id=?", (st.run_id,)).fetchone()[0] or "{}")
        db.conn.execute("UPDATE runs SET week=?, summary_json=? WHERE id=?", (st.week, json.dumps(base | {
            "source_run_cluster": st.cluster_run, "reselect": {"variant": variant, "plan_run": plan_run, "source_run": st.run_id,
                                                               "order": [v[1] for v in visible], "hidden": [h[1] for h in hidden]}},
            ensure_ascii=False), tr.run_id))
    tr.finish("ok")
    return tr.run_id


def use(db: DB, week: str, run_id: str) -> str:
    """그 주 현재판을 run_id로(되돌리기도 같은 명령). 이전 현재판 id를 돌려준다."""
    prev = db.conn.execute("SELECT current_run_id FROM weeks WHERE week=?", (week,)).fetchone()[0]
    if not db.conn.execute("SELECT 1 FROM topics WHERE run_id=? AND week=?", (run_id, week)).fetchone():
        raise ValueError(f"{run_id}: {week} 토픽이 없는 run")
    with db.conn:
        db.conn.execute("UPDATE weeks SET current_run_id=? WHERE week=?", (run_id, week))
    return prev


def save_json(path: Path, obj: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
