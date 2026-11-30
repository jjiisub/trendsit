"""묶기(같은 사건) 평가셋 표본: 주별 구성원 쌍을 층화해 뽑고 스냅숏을 고정한다(기획 120 3.1, 114 4.2).

    uv run python -m eval.pair_sample                                             # dev: W45~W46, 150쌍, seed 45
    uv run python -m eval.pair_sample --weeks 2026-W47,2026-W48 -n 80 --name same_event_v1_test --seed 47

- 구성원·벡터·유사도는 운영 묶기와 같다: 그 주 현재판 run(weeks.current_run_id)의 cluster_items에 든 구성원,
  근거 조립(trendsit.brief.evidence.week_evidence), 저장된 임베딩(글은 item_embeddings 본문 벡터, 영상·레포는
  member_embeddings, brief.yaml cluster.embed_text=body), 쌍 계산(trendsit.brief.cluster.build_pairs). 임베딩을 새로
  계산하지 않는다. 저장된 벡터가 없으면 멈춘다
- run이 기록한 쌍(cluster_pairs)은 그 sim을 쓴다. 영상·레포 벡터는 구성원 키로 덮어써지므로(레포는 주를 넘어 같은 키)
  run 뒤에 다시 만든 벡터로만 계산되는 쌍(기록 없음)은 유사도를 정확히 알 수 없어 뺀다
- DB는 mode=ro. 쓰지 않는다. 스냅숏·todo가 있으면 멈춘다(다시 만들려면 --force)
- 제외: 레포끼리 쌍(운영 규칙상 묶지 않음), 재게재로 합쳐진 쌍(item_same_as), 기준 문서 경계 사례 쌍
- 한 구성원은 표본 전체에서 최대 --cap쌍. 층을 못 채우면 부족분을 출력하고 멈춘다(--spill이면 인접 층으로 넘김)
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .relevance_common import KST, LABELS_DIR, ROOT, SNAPSHOTS_DIR, is_korean

DB_PATH = ROOT / "data" / "trendsit.db"
CRITERIA = ROOT / "eval" / "criteria" / "same_event_v1.md"
TODO_COLUMNS = ["order", "pair_id", "week", "a", "b", "stratum"]
# 114 4.2 표(30/20/20/15/10/5쌍)를 %로
STRATA = [("judge", 0.30), ("auto", 0.20), ("below", 0.20), ("name", 0.15), ("cross", 0.10), ("random", 0.05)]
# 뽑는 순서: 랜덤(기준선)을 먼저, 그다음 대상이 적은 층부터(겹치는 쌍을 큰 층이 먼저 가져가지 않게)
DRAW_ORDER = ["random", "auto", "name", "cross", "judge", "below"]
# --spill: 층이 모자라면 부족분을 넘길 층
ADJACENT = {"auto": "judge", "judge": "below", "below": "judge", "name": "judge", "cross": "below", "random": "below"}
BODY_CHARS = 2000


class Shortfall(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def connect_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def pair_id(week: str, a: str, b: str) -> str:
    a, b = sorted((a, b))
    return f"{week}__{a}__{b}"


# ---------- 운영 묶기 재현(읽기만) ----------
def _member_info(conn: sqlite3.Connection, m: Any) -> dict[str, Any]:
    """스냅숏의 a·b: 기준 문서 5장 입력(글 = item_texts 본문, 없으면 summary_feed / 영상 = 설명란 / 레포 = description +
    README 앞)."""
    if m.channel == "github":
        name = m.key.split(":", 1)[1]
        r = conn.execute("SELECT description, readme_head FROM repos WHERE full_name=?", (name,)).fetchone()
        body = "\n\n".join(x for x in ((r["description"], r["readme_head"]) if r else ()) if x)
        return {"id": m.key, "source": "github", "channel": "github", "lang": "ko" if is_korean(name) else "en",
                "title": name, "url": f"https://github.com/{name}", "published_at": None, "body": body[:BODY_CHARS]}
    r = conn.execute("SELECT i.source_id, i.title, i.url, i.published_at, i.summary_feed, t.text FROM items i "
                     "LEFT JOIN item_texts t ON t.item_id=i.id WHERE i.id=?", (m.item_id,)).fetchone()
    body = (r["summary_feed"] or "") if m.channel == "video" else (r["text"] or r["summary_feed"] or "")
    return {"id": m.key, "source": r["source_id"], "channel": m.channel, "lang": "ko" if is_korean(r["title"]) else "en",
            "title": r["title"] or "", "url": r["url"] or "", "published_at": r["published_at"],
            "body": body[:BODY_CHARS]}


def load_week(conn: sqlite3.Connection, week: str) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    """(쌍 목록, 구성원 정보, 통계). 쌍은 레포끼리 쌍을 포함한 전부(제외는 filter_pool)."""
    from trendsit.brief import aliases as al
    from trendsit.brief import cluster as cl
    from trendsit.brief.evidence import week_evidence
    from trendsit.core import config
    from trendsit.filter.embed import from_blob

    cfg = config.load("brief.yaml")
    model = config.load("filter.yaml").model
    if cfg.cluster.embed_text != "body":
        raise Shortfall([f"brief.yaml cluster.embed_text={cfg.cluster.embed_text}: 이 도구는 body 모드만 재현한다"])
    w = conn.execute("SELECT current_run_id FROM weeks WHERE week=?", (week,)).fetchone()
    if not w or not w["current_run_id"]:
        raise Shortfall([f"{week}: 현재판 run 없음"])
    run = w["current_run_id"]
    run_row = conn.execute("SELECT finished_at FROM runs WHERE id=?", (run,)).fetchone()
    finished = run_row["finished_at"] if run_row else None
    owner = {r["member"]: r["cluster_id"] for r in conn.execute(
        "SELECT ci.member, ci.cluster_id FROM cluster_items ci JOIN clusters c ON c.id=ci.cluster_id WHERE c.run_id=?",
        (run,))}
    ev = week_evidence(SimpleNamespace(conn=conn), week)  # 읽기만 하는 함수(SELECT만)
    members = {k: m for k, m in ev.members.items() if k in owner}
    not_now = sorted(set(owner) - set(ev.members))
    if not_now:
        raise Shortfall([f"{week}: run의 구성원 {len(not_now)}개를 지금 근거 조립으로 만들 수 없음(예: {not_now[:3]})"])
    vecs: dict[str, list[float]] = {}
    stale: set[str] = set()
    for k, m in members.items():
        if m.channel == "text":
            r = conn.execute("SELECT vec, created_at FROM item_embeddings WHERE model=? AND item_id=?",
                             (model, m.item_id)).fetchone()
        else:
            r = conn.execute("SELECT vec, created_at FROM member_embeddings WHERE model=? AND member=?",
                             (model, k)).fetchone()
        if r is None:
            raise Shortfall([f"{week}: {k}의 저장된 임베딩({model})이 없음. 새로 계산하지 않고 멈춘다"])
        vecs[k] = from_blob(r["vec"])
        if finished and (r["created_at"] or "") > finished:
            stale.add(k)
    table = al.decided_table(SimpleNamespace(conn=conn), list(members.values()), cfg)
    pairs, _ = cl.build_pairs(members, vecs, table, cfg)
    stored = {(r["a"], r["b"]): r for r in conn.execute(
        "SELECT a, b, sim, decided, answer, confidence FROM cluster_pairs WHERE run_id=?", (run,))}
    canon = {r["item_id"]: r["canonical_id"] for r in conn.execute("SELECT item_id, canonical_id FROM item_same_as")}
    info = {k: _member_info(conn, m) for k, m in members.items()}
    out, n_check, n_diff = [], 0, 0
    for p in pairs:
        s = stored.get((p.a, p.b)) or stored.get((p.b, p.a))
        if s is not None and p.a not in stale and p.b not in stale:
            n_check += 1
            n_diff += abs(s["sim"] - p.sim) > 1e-3
        ma, mb = members[p.a], members[p.b]
        out.append({
            "pair_id": pair_id(week, p.a, p.b), "week": week, "a": min(p.a, p.b), "b": max(p.a, p.b),
            "sim": s["sim"] if s is not None else p.sim, "sim_source": "run" if s is not None else "recomputed",
            "exact_sim": s is not None or not ({p.a, p.b} & stale),
            "channels": sorted((ma.channel, mb.channel)), "langs": sorted((info[p.a]["lang"], info[p.b]["lang"])),
            "specific_names": p.specific_names, "route_v0": p.route + (f":{p.via}" if p.via else ""),
            "cluster_same_v0": owner[p.a] == owner[p.b],
            "decide_v0": (bool(s["answer"]) if s is not None and s["decided"] and s["answer"] is not None else None),
            "decide_confidence_v0": s["confidence"] if s is not None and s["decided"] else None,
            "item_ids": [ma.item_id if ma.channel == "text" else None, mb.item_id if mb.channel == "text" else None],
        })
    for p in out:
        ia, ib = p["item_ids"]
        p["same_as"] = bool(ia and ib and (canon.get(ia, ia) == canon.get(ib, ib)))
    stats = {"run": run, "members": len(members), "pairs": len(out), "stale_vec_members": sorted(stale),
             "sim_check": {"stored_pairs_compared": n_check, "diff_gt_1e-3": n_diff}}
    return out, info, stats


# ---------- 제외 ----------
def boundary_pairs(path: Path) -> set[frozenset[str]]:
    """기준 문서 '경계 사례' 절의 쌍: 표의 a·b 열 + 본문에 'x:… / y:…'로 언급된 쌍."""
    text = path.read_text(encoding="utf-8")
    parts = re.split(r"^(## .*)$", text, flags=re.M)
    sec = next((parts[i + 1] for i in range(1, len(parts), 2) if "경계 사례" in parts[i]), "")
    out: set[frozenset[str]] = set()
    key = r"(?:it:\d+|vd:[A-Za-z0-9_-]+|rp:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"
    for line in sec.splitlines():
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) >= 3 and re.fullmatch(r"\d{4}-W\d{2}", cells[0]):
            out.add(frozenset((cells[1], cells[2])))
    for a, b in re.findall(rf"({key})\s+/\s+({key})", sec):
        out.add(frozenset((a, b)))
    return out


def filter_pool(pairs: list[dict[str, Any]], boundary: set[frozenset[str]]) -> tuple[list[dict[str, Any]], Counter]:
    excluded: Counter = Counter()
    keep = []
    for p in pairs:
        if p["channels"] == ["github", "github"]:
            excluded["레포끼리(운영상 묶지 않음)"] += 1
        elif p.get("same_as"):
            excluded["재게재로 합쳐진 쌍(item_same_as)"] += 1
        elif frozenset((p["a"], p["b"])) in boundary:
            excluded["기준 문서 경계 사례"] += 1
        elif not p["exact_sim"]:
            excluded["유사도 재현 불가(run 뒤 다시 만든 벡터, run 기록 없음)"] += 1
        else:
            keep.append(p)
    return keep, excluded


# ---------- 층 ----------
def quotas(n: int) -> dict[str, int]:
    raw = {k: n * p for k, p in STRATA}
    q = {k: math.floor(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: (-(raw[k] - q[k]), [s for s, _ in STRATA].index(k)))[:n - sum(q.values())]:
        q[k] += 1
    return q


def eligible(p: dict[str, Any], stratum: str, border: float, auto: float, below_from: float,
             cross_min: float) -> bool:
    s = p["sim"]
    if stratum == "judge":
        return border <= s < auto
    if stratum == "auto":
        return s >= auto
    if stratum == "below":
        return below_from <= s < border
    if stratum == "name":
        return bool(p["specific_names"]) and not p["cluster_same_v0"]
    if stratum == "cross":
        mixed = p["langs"][0] != p["langs"][1] or p["channels"][0] != p["channels"][1]
        return mixed and (s >= cross_min or bool(p["specific_names"]))
    if stratum == "random":
        return True
    raise ValueError(stratum)


def draw(pairs: list[dict[str, Any]], n: int, seed: int, cap: int = 4, border: float = 0.65, auto: float = 0.80,
         below_from: float = 0.50, cross_min: float = 0.50, spill: bool = False
         ) -> tuple[list[tuple[dict[str, Any], str]], list[str]]:
    """((쌍, 층) 목록, 넘김 기록). 부족하면 Shortfall(spill이면 인접 층에서 채우고 기록)."""
    rng = random.Random(seed)
    pool = sorted(pairs, key=lambda p: p["pair_id"])
    q = quotas(n)
    used: set[str] = set()
    per: Counter = Counter()
    picked: dict[str, list[dict[str, Any]]] = {s: [] for s, _ in STRATA}
    th = (border, auto, below_from, cross_min)

    def take(stratum: str, k: int, label: str) -> int:
        cand = [p for p in pool if p["pair_id"] not in used and eligible(p, stratum, *th)]
        rng.shuffle(cand)
        got = 0
        for p in cand:
            if got >= k:
                break
            if per[p["a"]] >= cap or per[p["b"]] >= cap:
                continue
            picked[label].append(p)
            used.add(p["pair_id"])
            per[p["a"]] += 1
            per[p["b"]] += 1
            got += 1
        return got

    short: dict[str, int] = {}
    for stratum in DRAW_ORDER:
        got = take(stratum, q[stratum], stratum)
        if got < q[stratum]:
            short[stratum] = q[stratum] - got
    notes: list[str] = []
    if short and not spill:
        raise Shortfall([f"{s} 층: 필요 {q[s]}쌍, 뽑은 {q[s] - d}쌍(글당 {cap}쌍 상한 안)" for s, d in short.items()])
    for s in DRAW_ORDER:
        if s not in short:
            continue
        to = ADJACENT[s]
        got = take(to, short[s], to)
        notes.append(f"{s} 층 부족 {short[s]}쌍 → {to} 층에서 {got}쌍 더 뽑음")
        if got < short[s]:
            raise Shortfall(notes + [f"{to} 층도 {short[s] - got}쌍 부족"])
    out = [(p, s) for s, lst in picked.items() for p in lst]
    rng.shuffle(out)
    return out, notes


# ---------- 출력 ----------
def snapshot_row(p: dict[str, Any], stratum: str, info: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {"pair_id": p["pair_id"], "week": p["week"], "a": info[p["a"]], "b": info[p["b"]], "sim": p["sim"],
            "cluster_same_v0": p["cluster_same_v0"], "decide_v0": p["decide_v0"],
            "decide_confidence_v0": p["decide_confidence_v0"], "route_v0": p["route_v0"], "sim_source": p["sim_source"],
            "specific_names": p["specific_names"], "stratum": stratum}


def sim_bin(s: float) -> str:
    edges = [0.0, 0.3, 0.5, 0.55, 0.65, 0.8, 0.9, 1.01]
    for lo, hi in zip(edges, edges[1:], strict=False):
        if s < hi:
            return f"{lo:.2f}~{min(hi, 1.0):.2f}"
    return "1.00"


def summary(sample: list[tuple[dict[str, Any], str]], info: dict[str, dict[str, Any]]) -> str:
    def table(title: str, c: Counter) -> str:
        return f"{title}: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0]))))

    pa = [(info[p["a"]], info[p["b"]]) for p, _ in sample]
    per = Counter(x for p, _ in sample for x in (p["a"], p["b"]))
    return "\n".join([
        f"표본 {len(sample)}쌍(구성원 {len(per)}개, 한 구성원 최대 {max(per.values()) if per else 0}쌍)",
        table("층별", Counter(s for _, s in sample)),
        table("주별", Counter(p["week"] for p, _ in sample)),
        table("채널 쌍", Counter("↔".join(p["channels"]) for p, _ in sample)),
        table("언어 쌍", Counter("↔".join(p["langs"]) for p, _ in sample)),
        table("소스(쌍의 양쪽)", Counter(x["source"] for a, b in pa for x in (a, b))),
        "유사도: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(sim_bin(p["sim"]) for p, _ in sample).items())),
        table("cluster_same_v0", Counter(p["cluster_same_v0"] for p, _ in sample)),
        table("decide_v0", Counter(p["decide_v0"] for p, _ in sample)),
        table("route_v0", Counter(p["route_v0"] for p, _ in sample)),
        table("sim 출처", Counter(p["sim_source"] for p, _ in sample)),
    ])


def write_outputs(sample: list[tuple[dict[str, Any], str]], info: dict[str, dict[str, Any]], todo: Path,
                  snap_dir: Path, meta: dict[str, Any]) -> None:
    todo.parent.mkdir(parents=True, exist_ok=True)
    with todo.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TODO_COLUMNS)
        w.writeheader()
        for i, (p, s) in enumerate(sample, 1):
            w.writerow({"order": i, "pair_id": p["pair_id"], "week": p["week"], "a": p["a"], "b": p["b"], "stratum": s})
    snap_dir.mkdir(parents=True, exist_ok=True)
    with (snap_dir / "pairs.jsonl").open("w", encoding="utf-8") as f:
        for p, s in sample:
            f.write(json.dumps(snapshot_row(p, s, info), ensure_ascii=False) + "\n")
    (snap_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load_weeks(db: Path, weeks: list[str]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    conn = connect_ro(db)
    try:
        pairs, info, stats = [], {}, {}
        for wk in weeks:
            p, i, s = load_week(conn, wk)
            pairs += p
            info |= i  # 같은 키(레포)는 주가 달라도 같은 정보
            stats[wk] = s
        return pairs, info, stats
    finally:
        conn.close()


def main(argv: list[str] | None = None, out=sys.stdout, loader=load_weeks) -> int:
    ap = argparse.ArgumentParser(description="묶기 평가셋 쌍 표본·스냅숏")
    ap.add_argument("--weeks", default="2026-W45,2026-W46")
    ap.add_argument("-n", "--n", type=int, default=150)
    ap.add_argument("--seed", type=int, default=45)
    ap.add_argument("--name", default="same_event_v1_dev", help="스냅숏 폴더와 todo 파일 이름")
    ap.add_argument("--cap", type=int, default=4, help="한 구성원이 표본에 나오는 최대 쌍 수")
    ap.add_argument("--below-from", type=float, default=0.50, help="'문턱 바로 아래' 층의 아래 끝(위 끝은 border)")
    ap.add_argument("--cross-min", type=float, default=0.50,
                    help="교차 층 자격: 유사도 이 이상이거나 구체 이름 공유(아주 먼 교차 쌍은 랜덤 층과 같아서)")
    ap.add_argument("--spill", action="store_true", help="층이 모자라면 부족분을 인접 층에서 채운다(기록함)")
    ap.add_argument("--db", type=Path, default=DB_PATH)
    ap.add_argument("--criteria", type=Path, default=CRITERIA)
    ap.add_argument("--snapshots", type=Path, default=SNAPSHOTS_DIR)
    ap.add_argument("--labels-dir", type=Path, default=LABELS_DIR)
    ap.add_argument("--force", action="store_true", help="기존 스냅숏·todo를 다시 만든다")
    a = ap.parse_args(argv)

    from trendsit.core import config

    th = config.load("brief.yaml").cluster.thresholds
    border, auto = th.border, th.auto
    weeks = [w.strip() for w in a.weeks.split(",") if w.strip()]
    todo = a.labels_dir / f"{a.name}.todo.csv"
    snap_dir = a.snapshots / a.name
    if (todo.exists() or (snap_dir / "pairs.jsonl").exists()) and not a.force:
        print(f"이미 있음: {todo} 또는 {snap_dir} (다시 뽑으려면 --force)", file=out)
        return 1
    try:
        pairs, info, stats = loader(a.db, weeks)
    except Shortfall as e:
        print("멈춤: 운영 묶기를 재현할 수 없음", file=out)
        for p in e.problems:
            print(f"- {p}", file=out)
        return 2
    for wk, s in stats.items():
        print(f"{wk}: run {s['run']}, 구성원 {s['members']}, 쌍 {s['pairs']}, run 뒤 다시 만든 벡터 "
              f"{len(s['stale_vec_members'])}개, run 기록 sim과 재계산 차이 > 0.001: "
              f"{s['sim_check']['diff_gt_1e-3']}/{s['sim_check']['stored_pairs_compared']}", file=out)
    pool, excluded = filter_pool(pairs, boundary_pairs(a.criteria))
    print("제외: " + (", ".join(f"{k} {v}" for k, v in excluded.items()) or "없음"), file=out)
    elig = {s: sum(eligible(p, s, border, auto, a.below_from, a.cross_min) for p in pool) for s, _ in STRATA}
    print(f"문턱: border {border}, auto {auto}(brief.yaml), 아래 층 {a.below_from}~{border}", file=out)
    print("층 자격(겹침 포함): " + ", ".join(f"{k} {v}" for k, v in elig.items()), file=out)
    try:
        sample, notes = draw(pool, a.n, a.seed, a.cap, border, auto, a.below_from, a.cross_min, a.spill)
    except Shortfall as e:
        print(f"멈춤: {','.join(weeks)} 쌍으로 층을 채울 수 없음", file=out)
        for p in e.problems:
            print(f"- {p}", file=out)
        print("부족분을 인접 층으로 넘기려면 --spill(기간은 넓히지 않는다)", file=out)
        return 2
    meta = {"weeks": weeks, "n": a.n, "seed": a.seed, "cap": a.cap, "thresholds": {
        "border": border, "auto": auto, "below_from": a.below_from, "cross_min": a.cross_min},
        "quotas": quotas(a.n), "eligible": elig, "excluded": dict(excluded), "spill": notes, "stats": stats,
        "created_at": datetime.now(KST).isoformat(timespec="seconds"), "db": "data/trendsit.db(mode=ro)",
        "embedding": "저장된 임베딩(글 item_embeddings 본문 / 영상·레포 member_embeddings), build_pairs 코사인"}
    write_outputs(sample, info, todo, snap_dir, meta)
    print(f"라벨할 목록: {todo}\n스냅숏: {snap_dir / 'pairs.jsonl'}", file=out)
    print(summary(sample, info), file=out)
    for n_ in notes:
        print(f"넘김: {n_}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
