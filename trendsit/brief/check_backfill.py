"""지난 발행본의 배지(옛 checks_json = 위치 문자열 목록)를 사유 기록(check_records)으로 바꾼다(2026-11-30 정책 (b)).

LLM 0원. 저장된 verdicts(코드·검수자 판정)와 작성 단계 기록(steps.detail.dropped_diagrams)을 거꾸로 맞춰 위치마다
유래·종류·사유·최종판에 남았는지를 채운다. 검수자 기록의 still_present는 '마지막 검수 판정이 같은 위치·유형을 지적했는가'
(작성 루프 _settle_critic과 같은 기준), 코드 기록은 '마지막 코드 판정에 남았는가'. 이미 새 형식인 토픽은 건너뛴다(여러 번 돌려도 같음).
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from ..core.artifacts_brief import TopicPage
from ..core.db import DB
from . import check_records as cr
from .revision import top_loc


def _dropped_sections(db: DB, run_id: str, topic_id: str) -> dict[str, str]:
    """작성 단계 기록에서 시각 요소를 지운 절 → 남은 이슈 문구(마지막 기록)."""
    out: dict[str, str] = {}
    for r in db.conn.execute("SELECT detail FROM steps WHERE run_id=? AND role='writer' AND kind='code' ORDER BY id", (run_id,)):
        d = json.loads(r["detail"] or "{}")
        if d.get("topic_id") == topic_id:
            out = {x["section"]: x.get("issue") or "" for x in d.get("dropped_diagrams") or []}
    return out


def topic_records(db: DB, run_id: str, topic_id: str, old_locs: list[str], page: TopicPage) -> list[dict[str, Any]]:
    vs = db.conn.execute("SELECT checker, status, issues_json FROM verdicts WHERE run_id=? AND topic_id=? ORDER BY id",
                         (run_id, topic_id)).fetchall()
    rounds = [(v["checker"], v["status"], json.loads(v["issues_json"] or "[]")) for v in vs]
    critics = [r for r in rounds if r[0] == "critic"]
    codes = [r for r in rounds if r[0] == "code"]
    last_critic = critics[-1][2] if critics and critics[-1][1] == "reject" else []
    last_code = codes[-1][2] if codes and codes[-1][1] == "reject" else []
    dropped = _dropped_sections(db, run_id, topic_id)
    out: list[dict[str, Any]] = []
    if any(st == "reject" and not issues for _c, st, issues in critics):
        out.append(cr.record("summary", "critic_fail", None, "검수 실패(검수자 호출이 재시도까지 실패)"))
    for loc in old_locs:
        recs: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        for checker, _st, issues in rounds:
            left = last_critic if checker == "critic" else last_code
            for i in issues:
                if top_loc(i["loc"]) != loc:
                    continue
                key = (checker, *cr.repeat_key(i))
                recs[key] = cr.from_issue(i, checker, still_present=cr.same_issue(cr.from_issue(i, checker), left))
        out += recs.values()
        if loc in dropped:
            out.append(cr.record(loc, "visual_dropped", None, dropped[loc], still_present=False))
        elif loc.startswith("head_tiles"):
            out.append(cr.record(loc, "visual_dropped", None, "머리 타일 뺌", still_present=False))
        elif not recs and not (loc == "summary" and out and out[0]["origin"] == "critic_fail"):
            out.append(cr.record(loc, "legacy", None, "사유 역추적 못 함(상한·근거 정리 등)", still_present=False))
    return cr.settle(out, page)


def backfill(db: DB, apply: bool = False) -> dict[str, Any]:
    """발행된 주 현재판 토픽 전부. apply=False면 쓰지 않고 집계만."""
    rows = db.conn.execute(
        "SELECT t.run_id, t.topic_id, t.week, t.checks_json FROM topics t JOIN weeks w ON w.week=t.week AND w.current_run_id=t.run_id "
        "WHERE w.status='published' AND t.status!='failed' ORDER BY t.week, t.rank").fetchall()
    stats: Counter[str] = Counter()
    by_origin: Counter[str] = Counter()
    public: list[dict[str, Any]] = []
    updates = []
    for r in rows:
        old = cr.load(r["checks_json"])
        stats["topics"] += 1
        stats["old_badge_topics"] += bool(old)
        stats["old_badges"] += len(old)
        if any(x["origin"] != "legacy" for x in old):
            stats["skipped_new_format"] += 1
            recs = old
        else:
            pj = db.conn.execute("SELECT page_json FROM topic_pages WHERE run_id=? AND topic_id=? ORDER BY round DESC, id DESC LIMIT 1",
                                 (r["run_id"], r["topic_id"])).fetchone()
            if pj is None:
                continue
            page = TopicPage.model_validate_json(pj["page_json"])
            recs = topic_records(db, r["run_id"], r["topic_id"], [x["loc"] for x in old], page)
            updates.append((cr.dump(recs), r["run_id"], r["topic_id"]))
            marks, failed = cr.public_marks(recs, page)
            if marks or failed:
                stats["public_topics"] += 1
                stats["public_marks"] += len(marks) + int(failed)
                public.append({"topic": r["topic_id"], "marks": marks, "critic_failed": failed,
                               "records": [x for x in recs if cr.is_public(x)]})
        by_origin.update(x["origin"] for x in recs)
    if apply and updates:
        with db.conn:
            db.conn.executemany("UPDATE topics SET checks_json=? WHERE run_id=? AND topic_id=?", updates)
    return {"stats": dict(stats), "by_origin": dict(by_origin), "public": public, "written": len(updates) if apply else 0}
