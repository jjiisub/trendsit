"""관리 서버 명령(COMMON 9장: 스펙별 파일의 register): admin serve."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any


def cmd_serve(args: argparse.Namespace) -> int:
    from .admin.server import serve

    serve(args.port, Path(args.admin_dir) if args.admin_dir else None, Path(args.db) if args.db else None,
          Path(args.site_json) if args.site_json else None)
    return 0


def cmd_features(args: argparse.Namespace) -> int:
    """지난 주차의 순서 기준 특징 파일(rank_features/<주>.json)을 채운다. DB + 로컬 임베딩(관심 유사도), LLM 없음.
    weekly 선별 단계가 앞으로는 이 파일을 직접 남긴다. 로컬 모델 시간대(00:00~01:40, 02:50~07:00)에 돌린다."""
    import json

    from .brief import cluster as cl
    from .brief import rank
    from .brief import select as sel
    from .brief.evidence import week_days, week_evidence
    from .core import config
    from .core.db import DB
    from .filter.embed import embed_interests, make_embedder

    db = DB(Path(args.db) if args.db else config.ROOT / "data" / "trendsit.db")
    w = db.conn.execute("SELECT current_run_id FROM weeks WHERE week=?", (args.week,)).fetchone()
    if not w or not w["current_run_id"]:
        print(f"{args.week}: 발행된 weekly run 없음")
        return 1
    sj = json.loads(db.conn.execute("SELECT summary_json FROM runs WHERE id=?", (w["current_run_id"],)).fetchone()[0] or "{}")
    crun = sj.get("cluster_run") or w["current_run_id"]
    cfg, flt = config.load("brief.yaml"), config.load("filter.yaml")
    embedder = make_embedder(args.embedder, flt)
    interests = embed_interests(embedder, flt)
    ev = week_evidence(db, args.week)
    cl.score_video_relevance(ev, embedder, interests, cfg)
    sims = cl.interest_similarity(db, list(ev.members.values()), embedder, interests)
    pool = sel.candidate_pool(db, crun, ev, sims)
    src = config.load("sources.yaml")
    names = {r["id"]: r["name"] for r in db.conn.execute("SELECT id, name FROM sources")}
    prio = {names.get(s.id, s.name): s.priority for s in [*src.text, *src.video]}
    feats = rank.features(pool, ev.members, week_days(args.week)[1], prio, rank.same_as_sites(db.conn, args.week))
    lexi = [f.cluster_id for f in rank.order(feats, "lexicographic", None)]
    out = rank.save(args.week, feats, {"limit": cfg.select.max_candidates, "lexicographic": lexi, "backfill": True},
                    Path(args.out) if args.out else None)
    print(f"{args.week}: 묶음 {len(feats)}개 → {out}")
    return 0


def register(sub: Any) -> None:
    a = sub.add_parser("admin", help="관리 서버(/admin/, 127.0.0.1만)")
    asub = a.add_subparsers(dest="admin_cmd", required=True)
    s = asub.add_parser("serve", help="관리 서버 실행. Access 설정이 필요(로컬 개발만 TRENDSIT_ADMIN_INSECURE_NO_ACCESS=1)")
    s.add_argument("--port", type=int, default=8790)
    s.add_argument("--admin-dir", help="사용자 설정 폴더(기본 TRENDSIT_ADMIN_DIR 또는 data/admin)")
    s.add_argument("--db", help="읽기 전용으로 열 DB(기본 data/trendsit.db)")
    s.add_argument("--site-json", help="실행 기록을 읽을 site.json(기본 data/site.json)")
    s.set_defaults(fn=cmd_serve)
    f = asub.add_parser("features", help="지난 주차 순서 기준 특징 파일 채우기(로컬 임베딩, LLM 없음)")
    f.add_argument("--week", required=True, help="예: 2026-W48")
    f.add_argument("--db", help="DB(기본 data/trendsit.db)")
    f.add_argument("--out", help="출력 폴더(기본 data/admin/rank_features)")
    f.add_argument("--embedder", default="real", choices=["real", "mock"])
    f.set_defaults(fn=cmd_features)
