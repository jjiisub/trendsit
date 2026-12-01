"""다시 고르기(brief/reselect.py)와 run 행 옮기기(brief/runs_io.py): 순서·겹침·판 조립·숨김·되돌리기·옮기기. 임시 DB만 쓴다."""

from __future__ import annotations

import json

import pytest

from tests.test_export import make_db, page
from trendsit.brief import rank, runs_io
from trendsit.brief import reselect as rs
from trendsit.brief.select import Applied
from trendsit.export import build


def feat(cid: int, rel: float = 1.0, sources: float = 0.33, articles: float = 0.0, interest: float = 0.5, score: float = 10.0) -> rank.Features:
    return rank.Features(cluster_id=cid, label=f"c{cid}", score=score, sim=0.5, relevance=rel, sources=sources, interest=interest,
                         recency=0.5, priority=0.5, sites=["A"], latest="2026-10-10", channels={"text": 1}, articles=articles, n_articles=1)


def state(topics=()) -> rs.WeekState:
    return rs.WeekState("2026-W41", "r41", "r41", [dict(t) for t in topics])


def test_ranked_rows_weighted_order_parts_and_dropped():
    feats = [feat(1, articles=0.0, score=99), feat(2, articles=1.0, score=1), feat(3, rel=0.0, score=50)]
    rows = rs.ranked_rows(feats, state([{"topic_id": "t1", "cluster_ids": [1], "hidden": False}]), rs.PLAN_B, {3: "judge_drop:기술외"})
    assert [r.f.cluster_id for r in rows][:2] == [2, 1]  # 다룬 글 수가 지금 규칙(score)을 이김
    assert [r.pos for r in rows] == [1, 2, 0] and rows[2].dropped == "judge_drop:기술외"
    assert rows[1].topic_id == "t1" and rows[1].lexi_pos == 1
    assert all(abs(sum(r.parts.values()) - r.score) < 1e-3 for r in rows)
    by = {r.f.cluster_id: r for r in rows}
    assert rs.topic_score([1, 2], by) == by[2].score  # 합친 토픽 = 구성 묶음 최고값


def test_overlap_maps_shared_cluster_and_lists_unpicked():
    st = state([{"topic_id": "old-a", "cluster_ids": [1], "hidden": False}, {"topic_id": "old-b", "cluster_ids": [2], "hidden": False},
                {"topic_id": "old-c", "cluster_ids": [3], "hidden": False}])
    ap = [Applied("new-a", 1, True, [1, 5], [], "new", None, "", ""), Applied("new-x", 2, False, [7], [], "new", None, "", ""),
          Applied("new-c", 3, False, [3], [], "new", None, "", "")]
    m, unpicked = rs.overlap(ap, st)
    assert m == {"new-a": "old-a", "new-c": "old-c"} and unpicked == ["old-b"]
    assert "더 합침" in rs.reuse_note(ap[0], {1}) and rs.reuse_note(ap[2], {3}).startswith("같은 묶음")


def test_dropped_clusters_only_when_all_members_drop():
    members = {1: [10, 11], 2: [20], 3: []}
    v = {10: {"decision": "drop", "reason": "judge_drop:기술외"}, 11: {"decision": "keep", "reason": "judge_keep"},
         20: {"decision": "drop", "reason": "judge_drop:정책·사회발언"}}
    assert rs.dropped_clusters(members, v) == {2: "judge_drop:정책·사회발언"}


def _plan_db(tmp_path):
    """W41 현재판 r41(w41-a 묶음 1, w41-b 묶음 2) + 다시 고른 run p1(w41-a 재사용, 새 w41-c 묶음 3)."""
    db = make_db(tmp_path)
    c = db.conn
    c.execute("UPDATE topics SET cluster_ids_json='[1]' WHERE topic_id='w41-a'")
    c.execute("UPDATE topics SET cluster_ids_json='[2]' WHERE topic_id='w41-b'")
    c.execute("INSERT INTO runs(id, kind, spec, started_at, status, week, summary_json) VALUES ('p1','reselect','S5','2026-12-02T09:00',"
              "'ok','2026-W41',?)", (json.dumps({"reselect": {"reused": {"w41-a": "w41-a"}}}),))
    rs.copy_topic(db, "r41", "p1", "w41-a", rank=2, lead=0, hidden=0)
    c.execute("INSERT INTO topics(run_id, topic_id, week, cluster_ids_json, rank, lead, relation_type, status, final_round, title, summary) "
              "VALUES ('p1','w41-c','2026-W41','[3]',1,1,'new','checked',1,'새 토픽','요약')")
    c.execute("INSERT INTO topic_pages(run_id, topic_id, round, page_json) VALUES ('p1','w41-c',1,?)", (page("새 토픽"),))
    for eid, member in (("it:1#q1", "it:1"), ("it:2#q1", "it:2"), ("it:1#q2", "it:1"), ("rp:a/b", "rp:a/b")):
        c.execute("INSERT INTO topic_evidence(run_id, topic_id, evidence_id, member, field, idx) VALUES ('p1','w41-c',?,?,'point',0)",
                  (eid, member))
    c.commit()
    by = {r.f.cluster_id: r for r in rs.ranked_rows([feat(1, articles=0.0), feat(2, articles=0.5), feat(3, articles=1.0)],
                                                    rs.week_state(db, "2026-W41"), rs.PLAN_B)}
    return db, by


def _tracer(db):
    from trendsit.core.trace import Tracer

    return lambda note: Tracer(db, "reselect", "S5", note)


def test_assemble_only_hides_unpicked_old_topic_and_use_reverts(tmp_path):
    db, by = _plan_db(tmp_path)
    st = rs.week_state(db, "2026-W41")
    only = rs.assemble(db, _tracer(db), st, "p1", by, "only")
    union = rs.assemble(db, _tracer(db), st, "p1", by, "union")
    rows = {r["topic_id"]: (r["rank"], r["lead"], r["hidden"]) for r in db.conn.execute("SELECT * FROM topics WHERE run_id=?", (only,))}
    assert rows == {"w41-c": (1, 1, 0), "w41-a": (2, 0, 0), "w41-b": (3, 0, 1)}  # 점수 순, 안 뽑힌 기존 토픽은 숨김
    assert [r["topic_id"] for r in db.conn.execute("SELECT topic_id FROM topics WHERE run_id=? ORDER BY rank", (union,))] == \
        ["w41-c", "w41-b", "w41-a"]
    prev = rs.use(db, "2026-W41", only)
    assert prev == "r41"
    site = build(db)
    w = site["weeks"][0]
    assert w["topic_ids"] == ["w41-c", "w41-a"] and w["topic_count"] == 2
    hid = [t for t in site["topics"] if t.get("hidden")]
    assert [t["id"] for t in hid] == ["w41-b"]  # 상세 주소용으로는 내보냄, 목록에서는 빠짐
    assert "hidden" not in next(t for t in site["topics"] if t["id"] == "w41-a")
    rs.use(db, "2026-W41", prev)  # 되돌리기
    assert build(db)["weeks"][0]["topic_ids"] == ["w41-a", "w41-b"]
    with pytest.raises(ValueError):
        rs.use(db, "2026-W41", "없는-run")


def test_rows_export_import_roundtrip_refuses_duplicate_and_activates(tmp_path):
    db, by = _plan_db(tmp_path / "a")
    st = rs.week_state(db, "2026-W41")
    only = rs.assemble(db, _tracer(db), st, "p1", by, "only")
    f = tmp_path / "rows.json"
    assert runs_io.export_rows(db, ["p1", only], f) > 0
    dst = make_db(tmp_path / "b")  # 실행 DB 역할(다시 고르기 전 상태)
    before = build(dst)["weeks"][0]["topic_ids"]
    rep = runs_io.import_rows(dst, f, activate=only)
    assert rep["hash_mismatch"] == {} and rep["activated"]["previous"] == "r41"
    rs.use(db, "2026-W41", only)
    assert build(dst)["weeks"][0]["topic_ids"] == build(db)["weeks"][0]["topic_ids"] == ["w41-c", "w41-a"]
    with pytest.raises(runs_io.ImportRefused):
        runs_io.import_rows(dst, f)
    rs.use(dst, "2026-W41", "r41")
    assert build(dst)["weeks"][0]["topic_ids"] == before


def test_embed_stage_only_new_topics(tmp_path):
    from trendsit.brief import reselect_run as rr

    class Emb:
        model_id = "mock"

        def embed_docs(self, texts):
            return [[0.1, 0.2] for _ in texts]

    db, _ = _plan_db(tmp_path)
    db.conn.execute("UPDATE topics SET status='checked' WHERE run_id='p1'")
    db.conn.execute("INSERT INTO topic_embeddings(topic_id, run_id, model, dim, vec, text_hash) VALUES ('w41-a','p1','mock',2,x'00','h')")
    db.conn.commit()
    assert rr.embed_stage(db, "p1", Emb()) == 1
    assert {r[0] for r in db.conn.execute("SELECT topic_id FROM topic_embeddings WHERE run_id='p1'")} == {"w41-a", "w41-c"}
