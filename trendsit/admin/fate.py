"""지난주 글의 행방(관리 화면 홈 흐름·찾아서 조정하기). DB 읽기만, LLM·임베딩 없음.

한 주(발행된 주의 weekly run 기준)의 글·영상마다 흐름의 어디서 멈췄는지:
  kw    키워드에 안 걸림(items.filter_status filtered / no_keyword)
  ex    제외어에 걸림(excluded:<낱말>, w = 낱말)
  rel   관심과 멂(item_relevance drop, r = 점수)
  late  주간 발행이 시작된 뒤에 들어옴(created_at > weekly 시작)
  none  키워드는 통과했지만 묶음에 없음(판정 없이 지나감)
  pub   토픽이 됨(p = 토픽 순서)
  cand  편집장에게 갔지만 안 고름(n = 순서 기준 위치)
  rank  묶음 순서 n위(특징 파일이 있을 때. 편집장 몫 밖)
  tier  묶음 순서 n = [첫 자리, 끝 자리](특징 파일이 없어 같은 점수 무리로만 알 때)
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ..brief import rank as rk


@dataclass
class WeekCtx:
    week: str
    run_id: str
    cluster_run: str
    started_at: str
    published_at: str | None
    topics: dict[int, tuple[int, str]]  # cluster_id → (토픽 순서, 제목)
    editor: set[int]  # 편집장 입력 후보
    pos: dict[int, int]  # cluster_id → 순서 기준 위치(지금 저장된 정렬 규칙). 특징 파일이 없으면 빈 dict
    tiers: dict[int, list[int]]  # 특징 파일이 없을 때 같은 점수 무리 [첫, 끝]
    labels: dict[int, str]
    n_clusters: int
    n_repo_only: int
    limit: int
    feats: list[rk.Features] = field(default_factory=list)


def latest_week(conn: sqlite3.Connection) -> str | None:
    r = conn.execute("SELECT week FROM weeks WHERE status='published' AND current_run_id IS NOT NULL "
                     "ORDER BY week DESC LIMIT 1").fetchone()
    return r["week"] if r else None


def positions(feats: list[rk.Features], mode: str, weights: dict[str, Any] | None) -> dict[int, int]:
    """cluster_id → 순서 기준 위치. 운영 선정(brief/select.top_candidates)과 같은 rk.order 식."""
    return {f.cluster_id: i for i, f in enumerate(rk.order(feats, mode, weights), 1)}


def week_ctx(conn: sqlite3.Connection, week: str, limit: int = 20, features_dir: Any = None) -> WeekCtx | None:
    w = conn.execute("SELECT current_run_id, published_at FROM weeks WHERE week=?", (week,)).fetchone()
    if not w or not w["current_run_id"]:
        return None
    run = conn.execute("SELECT id, started_at, summary_json FROM runs WHERE id=?", (w["current_run_id"],)).fetchone()
    if not run:
        return None
    sj = json.loads(run["summary_json"] or "{}")
    crun = sj.get("cluster_run") or run["id"]
    topics = {}
    for t in conn.execute("SELECT cluster_ids_json, rank, title FROM topics WHERE run_id=?", (run["id"],)):
        for cid in json.loads(t["cluster_ids_json"] or "[]"):
            topics[int(cid)] = (t["rank"], t["title"] or "")
    editor: set[int] = set()
    p = conn.execute("SELECT plan_json FROM briefing_plans WHERE run_id=? ORDER BY id DESC LIMIT 1", (run["id"],)).fetchone()
    if p:
        editor = {int(d["cluster_id"]) for d in (json.loads(p["plan_json"] or "{}").get("decisions") or [])}
    cl = conn.execute("SELECT id, score, label, body_json FROM clusters WHERE run_id=?", (crun,)).fetchall()
    repo_only = {r["id"] for r in cl if json.loads(r["body_json"] or "{}").get("repo_only")}
    labels = {r["id"]: r["label"] or "" for r in cl}
    loaded = rk.load(week, features_dir)
    pos: dict[int, int] = {}
    tiers: dict[int, list[int]] = {}
    feats: list[rk.Features] = []
    if loaded:
        feats, meta = loaded
        limit = int(meta.get("limit") or limit)
        pos = positions(feats, "lexicographic", None)  # 관리 화면(api_views._week)은 저장된 규칙으로 다시 계산
    else:
        scores = sorted((r["score"] or 0 for r in cl if r["id"] not in repo_only), reverse=True)
        for r in cl:
            if r["id"] not in repo_only:
                s = r["score"] or 0
                tiers[r["id"]] = [scores.index(s) + 1, scores.index(s) + scores.count(s)]
    return WeekCtx(week, run["id"], crun, run["started_at"], w["published_at"], topics, editor, pos, tiers, labels,
                   len(cl) - len(repo_only), len(repo_only), limit, feats)


def week_rows(conn: sqlite3.Connection, week: str) -> list[sqlite3.Row]:
    """그 주 글·영상(레포 제외) + 본문 앞 2000자. 키워드 미리보기도 같은 행을 쓴다."""
    return conn.execute(
        "SELECT i.id, i.source_id, i.channel, i.title, i.day, i.summary_feed, i.filter_status AS fs, "
        "i.filter_reason AS fr, i.created_at, r.decision AS dec, r.score AS rs, r.reason AS rr, "
        "substr(t.text, 1, 2000) AS body "
        "FROM items i LEFT JOIN item_relevance r ON r.item_id=i.id LEFT JOIN item_texts t ON t.item_id=i.id "
        "WHERE i.week=? AND i.channel!='github' ORDER BY i.day DESC, i.id DESC", (week,)).fetchall()


_REL_REASON = {"low_similarity": "유사도 낮음", "below_gate": "유사도 기준 미달", "no_keyword": "키워드 미일치"}
_JUDGE_DROP = {"비AI개발": "비AI 개발 글", "비AI산업": "비AI 산업 글", "기술외": "기술 외 글", "언급만": "AI 언급만",
               "본문이상": "본문 이상", "지역소식": "지역 소식", "서비스공지": "서비스 공지",
               "과학·연구AI": "과학·연구 AI 글", "정책·사회발언": "정책·사회 발언"}


def rel_reason(code: str | None) -> str | None:
    """item_relevance.reason → 화면용 한국어 한 줄. 코드 접두사는 내보내지 않음."""
    code = (code or "").strip()
    if code.startswith("judge_drop:"):
        cat = code.split(":", 1)[1].strip()
        return _JUDGE_DROP.get(cat, cat) or None
    if code.startswith("excluded:"):
        return f"제외어 '{code.split(':', 1)[1]}'"
    return _REL_REASON.get(code)


def _member_items(conn: sqlite3.Connection, crun: str) -> dict[int, int]:
    vid = {f"vd:{r['video_id']}": r["item_id"] for r in conn.execute("SELECT item_id, video_id FROM videos")}
    out = {}
    for r in conn.execute("SELECT ci.cluster_id, ci.member FROM cluster_items ci JOIN clusters c ON c.id=ci.cluster_id "
                          "WHERE c.run_id=?", (crun,)):
        m = r["member"]
        if m.startswith("it:"):
            out[int(m[3:])] = r["cluster_id"]
        elif m in vid:
            out[vid[m]] = r["cluster_id"]
    return out


def items(conn: sqlite3.Connection, ctx: WeekCtx, rows: list[sqlite3.Row] | None = None) -> list[dict[str, Any]]:
    rows = rows if rows is not None else week_rows(conn, ctx.week)
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM sources")}
    mem = _member_items(conn, ctx.cluster_run)
    kws: dict[int, dict[str, str]] = {}
    for r in conn.execute("SELECT k.item_id, k.keyword_id, k.where_matched FROM item_keywords k JOIN items i "
                          "ON i.id=k.item_id WHERE i.week=?", (ctx.week,)):
        kws.setdefault(r["item_id"], {})[r["keyword_id"]] = r["where_matched"]
    out = []
    for r in rows:
        o: dict[str, Any] = {"id": r["id"], "t": r["title"] or "", "s": names.get(r["source_id"], r["source_id"]),
                             "sid": r["source_id"], "d": f"{int(r['day'][5:7])}/{int(r['day'][8:10])}",
                             "ch": r["channel"], "k": kws.get(r["id"], {})}
        fr = r["fr"] or ""
        if r["fs"] == "filtered" and fr == "no_keyword":
            o["f"] = "kw"
        elif r["fs"] == "filtered" and fr.startswith("excluded:"):
            o["f"], o["w"] = "ex", fr.split(":", 1)[1]
        elif r["id"] in mem:
            cid = mem[r["id"]]
            o["c"] = cid
            if cid in ctx.topics:
                o["f"], o["p"], o["n"] = "pub", ctx.topics[cid][0], ctx.pos.get(cid)
            elif cid in ctx.editor:
                o["f"], o["n"] = "cand", ctx.pos.get(cid)
            elif cid in ctx.pos:
                o["f"], o["n"] = "rank", ctx.pos[cid]
            else:
                o["f"], o["n"] = "tier", ctx.tiers.get(cid, [0, 0])
        elif r["dec"] == "drop":
            o["f"], o["r"] = "rel", round(r["rs"] or 0, 2)
            if why := rel_reason(r["rr"]):
                o["rw"] = why
        elif (r["created_at"] or "") > ctx.started_at:
            o["f"] = "late"
        else:
            o["f"] = "none"
        out.append(o)
    return out


def funnel(its: list[dict[str, Any]], ctx: WeekCtx, repos: int) -> dict[str, Any]:
    fate = Counter(o["f"] for o in its)
    return {"collected": len(its), "text": sum(o["ch"] == "text" for o in its),
            "video": sum(o["ch"] == "video" for o in its), "repos": repos, "kw": fate["kw"], "ex": fate["ex"],
            "rel": fate["rel"], "none": fate["none"], "late": fate["late"],
            "members": sum(fate[k] for k in ("pub", "cand", "rank", "tier")), "clusters": ctx.n_clusters,
            "editor": len(ctx.editor) or ctx.limit, "published": len({v[0] for v in ctx.topics.values()}),
            "fate": dict(fate)}
