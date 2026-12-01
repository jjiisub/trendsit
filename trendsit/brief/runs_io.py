"""run 단위 행 옮기기(2026-12-02): 사본 DB에서 만든 토픽(다시 고르기 판 등)을 돈을 다시 쓰지 않고 실행 DB로 옮긴다.

export_rows: run들의 runs·topics·topic_pages·verdicts·topic_evidence·topic_embeddings·briefing_plans·steps 행을 JSON 하나로.
import_rows: 같은 run id가 이미 있으면 통째로 거부(두 번 들이지 않음). steps는 새 id를 받고 topic_pages·verdicts의 step_id를 맞춘다.
--activate면 그 run의 주 현재판을 바꾸고 이전 현재판 id를 돌려준다(되돌리기 = reselect use). 검증용으로 토픽마다 최종 페이지 해시를 낸다.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

from ..core.db import DB

TABLES = ("topics", "topic_pages", "verdicts", "topic_evidence", "topic_embeddings", "briefing_plans")
STEP_REF = ("topic_pages", "verdicts")


class ImportRefused(Exception):
    pass


def _cols(db: DB, table: str) -> list[str]:
    return [r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")]


def _enc(v: Any) -> Any:
    return {"__b64": base64.b64encode(v).decode()} if isinstance(v, bytes) else v


def _dec(v: Any) -> Any:
    return base64.b64decode(v["__b64"]) if isinstance(v, dict) and "__b64" in v else v


def page_hashes(db: DB, run_id: str) -> dict[str, str]:
    """토픽 → 최종 페이지(가장 큰 round) 해시. 옮기기 전후 비교용."""
    out = {}
    for r in db.conn.execute("SELECT topic_id, page_json FROM topic_pages p WHERE run_id=? AND round="
                             "(SELECT MAX(round) FROM topic_pages q WHERE q.run_id=p.run_id AND q.topic_id=p.topic_id)", (run_id,)):
        out[r["topic_id"]] = hashlib.sha256(r["page_json"].encode()).hexdigest()[:16]
    return out


def export_rows(db: DB, runs: list[str], out: Path) -> int:
    data: dict[str, Any] = {"runs": [], "steps": [], "hashes": {}}
    n = 0
    for rid in runs:
        row = db.conn.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
        if row is None:
            raise ValueError(f"없는 run: {rid}")
        data["runs"].append(dict(row))
        data["steps"] += [dict(r) for r in db.conn.execute("SELECT * FROM steps WHERE run_id=? ORDER BY id", (rid,))]
        for t in TABLES:
            rows = [{k: _enc(v) for k, v in dict(r).items()} for r in db.conn.execute(f"SELECT * FROM {t} WHERE run_id=?", (rid,))]
            data.setdefault(t, []).extend(rows)
            n += len(rows)
        data["hashes"][rid] = page_hashes(db, rid)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return n + len(data["steps"]) + len(data["runs"])


def _insert(db: DB, table: str, row: dict[str, Any], skip: tuple[str, ...] = ()) -> int:
    have = set(_cols(db, table))
    cols = [c for c in row if c in have and c not in skip]
    cur = db.conn.execute(f"INSERT INTO {table}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          [_dec(row[c]) for c in cols])
    return cur.lastrowid or 0


def import_rows(db: DB, path: Path, activate: str | None = None) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    ids = [r["id"] for r in data["runs"]]
    if dup := [i for i in ids if db.conn.execute("SELECT 1 FROM runs WHERE id=?", (i,)).fetchone()]:
        raise ImportRefused(f"이미 있는 run: {dup}")
    if activate and activate not in ids:
        raise ImportRefused(f"--activate {activate}: 파일에 없는 run")
    step_map: dict[int, int] = {}
    with db.conn:
        for r in data["runs"]:
            _insert(db, "runs", r)
        for s in data["steps"]:
            step_map[s["id"]] = _insert(db, "steps", s, skip=("id",))
        for t in TABLES:
            for r in data.get(t, []):
                if t in STEP_REF and r.get("step_id") is not None:
                    r = r | {"step_id": step_map.get(r["step_id"])}
                _insert(db, t, r, skip=("id",) if t in ("topic_pages", "verdicts", "briefing_plans") else ())
    bad = {rid: sorted(k for k, h in hs.items() if page_hashes(db, rid).get(k) != h) for rid, hs in data["hashes"].items()}
    rep: dict[str, Any] = {"runs": ids, "steps": len(step_map), "hash_mismatch": {k: v for k, v in bad.items() if v}}
    if activate:
        week = db.conn.execute("SELECT week FROM runs WHERE id=?", (activate,)).fetchone()[0]
        from .reselect import use

        rep["activated"] = {"week": week, "previous": use(db, week, activate), "now": activate}
    return rep
