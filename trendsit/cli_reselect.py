"""다시 고르기 명령(2026-12-02, brief/reselect.py): trendsit reselect table|judge|select|write|assemble|use, rows-export|rows-import.

단계마다 결과 파일을 data/admin/reselect/<주>/에 남기고 멈춘다(유료 단계 전에 사람이 볼 수 있게). 유료는 judge·select·write뿐.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .cli_brief import _week


def _out(week: str) -> Path:
    from .core.overlay import admin_dir

    return admin_dir() / "reselect" / week


def _weights(v: str | None) -> dict[str, int]:
    from .brief.rank import KEYS
    from .brief.reselect import PLAN_B

    if not v:
        return dict(PLAN_B)
    vals = [int(x) for x in v.split(",")]
    if len(vals) != len(KEYS):
        raise SystemExit(f"--weights는 {len(KEYS)}개({','.join(KEYS)})")
    return dict(zip(KEYS, vals, strict=True))


def _rows(db: Any, args: argparse.Namespace) -> tuple[Any, list[Any]]:
    from .brief import rank
    from .brief import reselect as rs

    st = rs.week_state(db, args.week)
    loaded = rank.load(args.week, Path(args.features_dir) if args.features_dir else None)
    if loaded is None:
        raise SystemExit(f"{args.week}: 순서 기준 특징 파일 없음(trendsit admin features --week, 로컬 모델 시간대)")
    jp = _out(args.week) / "judge.json"
    dropped = {int(k): v for k, v in json.loads(jp.read_text())["dropped"].items()} if jp.exists() else {}
    return st, rs.ranked_rows(loaded[0], st, _weights(args.weights), dropped)


def _db() -> Any:
    from .core.db import open_db

    return open_db()


def table_lines(rows: list[Any], top: int, st: Any) -> list[str]:
    titles = {t["topic_id"]: t["title"] for t in st.topics}
    out = ["| 순위 | 묶음 | 제목(대표 글) | 다룬 글 수 | 언급한 곳 수 | 관련성 | 소스 | 지금 규칙 순위 | 기존 토픽 | 점수 |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    shown = 0
    for r in rows:
        if shown >= top and not r.dropped:
            break
        f = r.f
        rel = {1.0: "높음", 0.5: "중간", 0.0: "낮음"}.get(f.relevance, f.relevance)
        old = f"{r.topic_id} {titles.get(r.topic_id, '')[:20]}" if r.topic_id else ""
        out.append(f"| {r.pos or '빠짐: ' + str(r.dropped)} | c{f.cluster_id} | {f.label[:40]} | {f.n_articles} | {len(f.sites)} | {rel} | "
                   f"{', '.join(f.sites)[:30]} | {r.lexi_pos} | {old} | {r.score:.3f} |")
        shown += 0 if r.dropped else 1
    return out


def cmd_table(args: argparse.Namespace) -> int:
    from .brief.reselect import save_json

    db = _db()
    st, rows = _rows(db, args)
    lines = table_lines(rows, args.top, st)
    d = _out(args.week)
    (d / "table.md").parent.mkdir(parents=True, exist_ok=True)
    (d / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    save_json(d / "table.json", [{"pos": r.pos, "cluster_id": r.f.cluster_id, "label": r.f.label, "score": r.score, "lexi_pos": r.lexi_pos,
                                   "topic_id": r.topic_id, "dropped": r.dropped, "parts": r.parts, "n_articles": r.f.n_articles,
                                   "sites": r.f.sites, "relevance": r.f.relevance, "channels": r.f.channels} for r in rows])
    print("\n".join(lines))
    print(f"→ {d / 'table.md'}")
    return 0


def _ctx(args: argparse.Namespace, note: str | None) -> Any:
    from .core import config
    from .core.context import open_ctx

    return open_ctx("reselect" if note else None, spec=config.current_spec(args.spec, "S5"), note=note)


def cmd_judge(args: argparse.Namespace) -> int:
    from .brief import reselect as rs

    ctx = _ctx(args, f"reselect judge {args.week}")
    try:
        st, rows = _rows(ctx.db, args)
        top = [r.f.cluster_id for r in rows if not r.dropped][: args.top]
        members = rs.member_items(ctx.db, top)
        ids = sorted({i for v in members.values() for i in v})
        before = ctx.budget.session_cost
        verdicts = rs.judge_items(ctx, ids)
        dropped = rs.dropped_clusters(members, verdicts)
        cost = round(ctx.budget.session_cost - before, 6)
        rs.save_json(_out(args.week) / "judge.json", {"clusters": top, "items": {str(k): v for k, v in verdicts.items()},
                                                      "dropped": {str(k): v for k, v in dropped.items()}, "cost_usd": cost})
    finally:
        ctx.tracer.finish("ok")
    print(f"글·영상 {len(ids)}건 판정(drop {sum(v['decision'] == 'drop' for v in verdicts.values())}), 묶음 {len(dropped)}개 빠짐, ${cost}")
    return 0


def cmd_select(args: argparse.Namespace) -> int:
    from .brief import reselect_run as rr

    ctx = _ctx(args, f"reselect select {args.week}")
    try:
        st, rows = _rows(ctx.db, args)
        res = rr.select_stage(ctx, st, rows)
    finally:
        ctx.tracer.finish("ok")
    from .brief.reselect import save_json

    save_json(_out(args.week) / "select.json", res)
    print(json.dumps({k: res[k] for k in ("plan_run", "source", "picked", "reused", "new", "unpicked_old")}, ensure_ascii=False, indent=1))
    return 0


def cmd_write(args: argparse.Namespace) -> int:
    from .brief import reselect_run as rr

    ctx = _ctx(args, None)
    res = rr.write_stage(ctx, args.week, args.run, args.max_usd)
    from .brief.reselect import save_json

    save_json(_out(args.week) / "write.json", res)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if not res.get("stopped") else 3


def cmd_rescreen(args: argparse.Namespace) -> int:
    from .brief import reselect_run as rr
    from .brief.reselect import save_json

    res = rr.rescreen_stage(_db(), args.week, args.run)
    save_json(_out(args.week) / "rescreen.json", res)
    for tid, v in res.items():
        print(f"{tid}: 그림 {v['figures']}/{v['raw_figures']}, 핵심 수치 {v['head_tiles']}/{v['raw_head_tiles']}, 버림 {len(v['dropped'])}")
    return 0


def cmd_embed(args: argparse.Namespace) -> int:
    from .brief import reselect_run as rr
    from .core import config
    from .filter.embed import make_embedder

    n = rr.embed_stage(_db(), args.run, make_embedder(args.embedder, config.load("filter.yaml")))
    print(f"{args.run}: 토픽 임베딩 {n}개(로컬 모델)")
    return 0


def cmd_assemble(args: argparse.Namespace) -> int:
    from .brief import reselect as rs
    from .core.trace import Tracer

    db = _db()
    st, rows = _rows(db, args)
    by = {r.f.cluster_id: r for r in rows}
    out = {v: rs.assemble(db, lambda note: Tracer(db, "reselect", "S5", note), st, args.run, by, v) for v in ("only", "union")}
    rs.save_json(_out(args.week) / "assemble.json", out | {"source_run": st.run_id})
    print(json.dumps(out | {"source_run": st.run_id}, ensure_ascii=False))
    return 0


def cmd_use(args: argparse.Namespace) -> int:
    from .brief import reselect as rs

    prev = rs.use(_db(), args.week, args.run)
    print(f"{args.week}: 현재판 {prev} → {args.run} (되돌리기: trendsit reselect use --week {args.week} --run {prev})")
    return 0


def cmd_rows_export(args: argparse.Namespace) -> int:
    from .brief import runs_io

    n = runs_io.export_rows(_db(), args.runs, Path(args.out))
    print(f"run {len(args.runs)}개, 행 {n}개 → {args.out}")
    return 0


def cmd_rows_import(args: argparse.Namespace) -> int:
    from .brief import runs_io

    try:
        rep = runs_io.import_rows(_db(), Path(args.file), activate=args.activate)
    except runs_io.ImportRefused as e:
        print(f"거부: {e}", file=sys.stderr)
        return 2
    print(json.dumps(rep, ensure_ascii=False))
    return 0


def register(sub: Any) -> None:
    r = sub.add_parser("reselect", help="발행된 주를 새 순서 기준으로 다시 고르기(사본 실험 → 행 단위로 옮김)")
    rsub = r.add_subparsers(dest="reselect_cmd", required=True)

    def common(p: Any, paid: bool = False) -> None:
        p.add_argument("--week", type=_week, required=True)
        p.add_argument("--weights", help="relevance,sources,articles,interest,recency,priority(기본 안 B 25,20,25,20,5,5)")
        p.add_argument("--features-dir", help="순서 기준 특징 파일 폴더(기본 data/admin/rank_features)")
        if paid:
            p.add_argument("--spec")

    t = rsub.add_parser("table", help="무료: 가중합 순서 위 N개 표")
    common(t)
    t.add_argument("--top", type=int, default=30)
    t.set_defaults(fn=cmd_table)
    j = rsub.add_parser("judge", help="유료: 위 N개 묶음 구성원에 관련성 판정 v2")
    common(j, paid=True)
    j.add_argument("--top", type=int, default=40)
    j.set_defaults(fn=cmd_judge)
    s = rsub.add_parser("select", help="유료 1회: 편집장이 위 후보에서 처음부터 고름(새 run, 현재판 불변)")
    common(s, paid=True)
    s.set_defaults(fn=cmd_select)
    w = rsub.add_parser("write", help="유료: select run의 새 토픽만 작성 ⇄ 검수")
    w.add_argument("--week", type=_week, required=True)
    w.add_argument("--run", required=True)
    w.add_argument("--max-usd", type=float, default=0.5, help="이 단계 상한(넘을 것 같으면 다음 토픽 전에 멈춤)")
    w.add_argument("--spec")
    w.set_defaults(fn=cmd_write)
    rc = rsub.add_parser("rescreen", help="무료: 새 토픽의 첫 작성 출력에서 그림·한눈에를 지금 검사 규칙으로 다시 거름")
    rc.add_argument("--week", type=_week, required=True)
    rc.add_argument("--run", required=True)
    rc.set_defaults(fn=cmd_rescreen)
    em = rsub.add_parser("embed", help="무료(로컬 모델 시간대): 새 토픽의 과거 대조용 임베딩. 옮긴 판 run마다")
    em.add_argument("--run", required=True)
    em.add_argument("--embedder", default="real", choices=["real", "mock"])
    em.set_defaults(fn=cmd_embed)
    a = rsub.add_parser("assemble", help="무료: 판 두 개(only·union)를 새 run으로")
    common(a)
    a.add_argument("--run", required=True, help="select run")
    a.set_defaults(fn=cmd_assemble)
    u = rsub.add_parser("use", help="그 주 현재판을 바꿈(되돌리기도 이것)")
    u.add_argument("--week", type=_week, required=True)
    u.add_argument("--run", required=True)
    u.set_defaults(fn=cmd_use)
    e = rsub.add_parser("rows-export", help="run들의 토픽 관련 행을 파일로(실행 DB로 옮길 때)")
    e.add_argument("--runs", nargs="+", required=True)
    e.add_argument("--out", required=True)
    e.set_defaults(fn=cmd_rows_export)
    i = rsub.add_parser("rows-import", help="rows-export 파일을 들임(이미 있는 run이면 거부). --activate면 현재판도 바꿈")
    i.add_argument("--file", required=True)
    i.add_argument("--activate", help="현재판으로 삼을 run id")
    i.set_defaults(fn=cmd_rows_import)
