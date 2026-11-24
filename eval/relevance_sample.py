"""관련성 평가셋 표본 추출: 기간 스냅숏을 고정하고 층화 표본(113 4장)을 뽑아 라벨할 목록을 만든다.

    uv run python -m eval.relevance_sample                      # dev: 2026-11-02~11-15, 120건, seed 45
    uv run python -m eval.relevance_sample --from 2026-10-26 --to 2026-11-15 --name relevance_v1_dev --force

- 기간은 items.day(글의 한국 시간 날짜, 파이프라인이 주·일 묶음에 쓰는 값) 기준. GitHub 릴리스(github 채널)는 제외
- DB는 읽기 전용(mode=ro)으로만 연다. 스냅숏이 이미 있으면 그것을 그대로 쓴다(고정). 다시 만들려면 --force
- 층(한 글은 한 층): random → border → dropped → excluded → minority 순서로 뽑는다. 랜덤 층은 전체에서 먼저 뽑는다
- 영어 최소 수는 랜덤 층을 건드리지 않고 다른 층 안에서 한국어 글을 같은 층의 영어 글로 바꿔 채운다
- 층을 채우지 못하면 무엇이 부족한지 출력하고 멈춘다(기간을 임의로 넓히지 않는다)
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
from typing import Any

from .relevance_common import (
    CRITERIA,
    KST,
    LABELS_DIR,
    ROOT,
    SNAPSHOTS_DIR,
    TODO_COLUMNS,
    boundary_ids,
    is_korean,
    load_snapshot,
)

DB_PATH = ROOT / "data" / "trendsit.db"
SEED_LABELS = LABELS_DIR / "relevance_seed.csv"
STRATA = [("random", 0.35), ("border", 0.25), ("dropped", 0.20), ("excluded", 0.05), ("minority", 0.15)]
TEXT_HEAD = 2000


class Shortfall(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


# ---------- 스냅숏 ----------
def connect_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def build_snapshot(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[dict[str, Any]]:
    """기간 글 전체(github 제외)의 입력·현재 판정·글 카드 relevance. 영상의 text_head는 설명."""
    rows = conn.execute(
        "SELECT i.id, i.source_id, i.channel, i.title, i.url, i.published_at, i.day, i.week, i.summary_feed, "
        "i.filter_status, i.filter_reason, t.text AS body, r.score, r.decision, r.reason, r.keyword_id, "
        "c.card_json, c.fallback FROM items i "
        "LEFT JOIN item_texts t ON t.item_id = i.id LEFT JOIN item_relevance r ON r.item_id = i.id "
        "LEFT JOIN item_cards c ON c.item_id = i.id AND c.version = 1 "
        "WHERE i.channel IN ('text', 'video') AND i.day >= ? AND i.day <= ? ORDER BY i.id",
        (date_from, date_to)).fetchall()
    out = []
    for r in rows:
        card = json.loads(r["card_json"]) if r["card_json"] else {}
        body = r["body"] or ""
        if r["channel"] == "video":
            body = body or (r["summary_feed"] or "")
        scored = r["decision"] is not None
        out.append({
            "id": r["id"], "source": r["source_id"], "channel": r["channel"],
            "lang": "ko" if is_korean(r["title"] or "") else "en",
            "title": r["title"] or "", "url": r["url"] or "", "published_at": r["published_at"] or "",
            "day": r["day"], "week": r["week"], "text_head": body[:TEXT_HEAD], "summary_feed": r["summary_feed"] or "",
            "keyword_status": r["filter_status"], "keyword_reason": r["filter_reason"] or "",
            "score_v0": round(r["score"], 6) if scored else None,
            "decision_v0": r["decision"] if scored else "",
            "reason_v0": r["reason"] if scored else "unscored",
            "keyword_id_v0": r["keyword_id"] if scored else "",
            "card_relevance": card.get("relevance", ""), "card_relevance_reason": card.get("relevance_reason", ""),
            "card_fallback": int(r["fallback"]) if r["fallback"] is not None else None,
        })
    return out


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").strip()).lower()


def seed_ids(conn: sqlite3.Connection, seed_csv: Path) -> set[int]:
    """relevance_seed.csv(소스·제목만 있음)의 글 id. 제목이 잘려 있을 수 있어 앞부분 일치로 찾는다."""
    if not seed_csv.exists():
        return set()
    with seed_csv.open(encoding="utf-8") as f:
        seeds = [(r["source"], _norm(r["title"])) for r in csv.DictReader(f)]
    ids = set()
    for src, title in seeds:
        for r in conn.execute("SELECT id, title FROM items WHERE source_id = ?", (src,)):
            t = _norm(r["title"])
            if title and (t == title or t.startswith(title) or title.startswith(t) and len(t) > 20):
                ids.add(r["id"])
    return ids


# ---------- 층화 ----------
def quotas(n: int) -> dict[str, int]:
    raw = {k: n * p for k, p in STRATA}
    q = {k: math.floor(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: (-(raw[k] - q[k]), [s for s, _ in STRATA].index(k)))[:n - sum(q.values())]:
        q[k] += 1
    return q


def _eff_reason(rec: dict[str, Any]) -> str:
    return rec["reason_v0"] if rec["decision_v0"] else (rec["keyword_reason"] or "unscored")


def eligible(rec: dict[str, Any], stratum: str, band: tuple[float, float], minority: set[str]) -> bool:
    if stratum == "random":
        return True
    if stratum == "border":
        return rec["decision_v0"] == "keep" and rec["score_v0"] is not None and band[0] <= rec["score_v0"] < band[1]
    if stratum == "dropped":
        return _eff_reason(rec) in ("no_keyword", "low_similarity")
    if stratum == "excluded":
        return _eff_reason(rec).startswith("excluded:")
    if stratum == "minority":
        return rec["source"] in minority
    raise ValueError(stratum)


def auto_minority(pool: list[dict[str, Any]], share: float) -> set[str]:
    c = Counter(r["source"] for r in pool)
    return {s for s, k in c.items() if k < share * len(pool)}


def draw(records: list[dict[str, Any]], n: int, seed: int, exclude: set[int], band: tuple[float, float] = (0.30, 0.45),
         minority: set[str] | None = None, minority_share: float = 0.10, per_source_min: int = 4,
         en_min: int = 30) -> tuple[list[tuple[dict[str, Any], str]], list[str]]:
    """((글, 층) 목록, 경고). 부족하면 Shortfall."""
    rng = random.Random(seed)
    pool = sorted((r for r in records if r["id"] not in exclude), key=lambda r: r["id"])
    minority = minority if minority is not None else auto_minority(pool, minority_share)
    q = quotas(n)
    problems, warnings = [], []
    if len(pool) < n:
        raise Shortfall([f"기간 글 {len(pool)}건 < 표본 {n}건"])
    used: set[int] = set()
    picked: dict[str, list[dict[str, Any]]] = {}

    def avail(stratum: str) -> list[dict[str, Any]]:
        return [r for r in pool if r["id"] not in used and eligible(r, stratum, band, minority)]

    for stratum in ("random", "border", "dropped", "excluded"):
        cand = avail(stratum)
        if len(cand) < q[stratum]:
            problems.append(f"{stratum} 층: 필요 {q[stratum]}건, 남은 대상 {len(cand)}건")
            take = cand
        else:
            take = rng.sample(cand, q[stratum])
        picked[stratum] = take
        used.update(r["id"] for r in take)

    # 소수 소스: 수량 적은 소스부터 한 건씩 돌아가며
    by_src: dict[str, list[dict[str, Any]]] = {}
    for r in avail("minority"):
        by_src.setdefault(r["source"], []).append(r)
    for lst in by_src.values():
        rng.shuffle(lst)
    order = sorted(by_src, key=lambda s: (len(by_src[s]), s))
    take = []
    while len(take) < q["minority"] and any(by_src[s] for s in order):
        for s in order:
            if by_src[s] and len(take) < q["minority"]:
                take.append(by_src[s].pop())
    if len(take) < q["minority"]:
        problems.append(f"minority 층({', '.join(sorted(minority)) or '대상 소스 없음'}): "
                        f"필요 {q['minority']}건, 남은 대상 {len(take)}건")
    picked["minority"] = take
    used.update(r["id"] for r in take)
    if problems:
        raise Shortfall(problems)

    # 영어 최소: 랜덤 층은 그대로, 다른 층 안에서 한국어 → 같은 층 영어로 교체
    def n_en() -> int:
        return sum(r["lang"] == "en" for lst in picked.values() for r in lst)

    for stratum in ("border", "dropped", "minority", "excluded"):
        if n_en() >= en_min:
            break
        ko = [r for r in picked[stratum] if r["lang"] == "ko"]
        en = [r for r in avail(stratum) if r["lang"] == "en"]
        rng.shuffle(ko)
        rng.shuffle(en)
        while ko and en and n_en() < en_min:
            out_r, in_r = ko.pop(), en.pop()
            picked[stratum][picked[stratum].index(out_r)] = in_r
            used.discard(out_r["id"])
            used.add(in_r["id"])
    if n_en() < en_min:
        raise Shortfall([f"영어 글: 필요 {en_min}건, 층 안에서 채울 수 있는 최대 {n_en()}건"])

    total = Counter(r["source"] for lst in picked.values() for r in lst)
    for s in sorted(minority):
        if total[s] < per_source_min:
            have = sum(1 for r in pool if r["source"] == s)
            warnings.append(f"소수 소스 {s}: 표본 {total[s]}건 < 최소 {per_source_min}건(기간 안 대상 {have}건 전부 사용)")
    out = [(r, s) for s, lst in picked.items() for r in lst]
    rng.shuffle(out)
    return out, warnings


# ---------- 출력 ----------
def write_todo(path: Path, sample: list[tuple[dict[str, Any], str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TODO_COLUMNS)
        w.writeheader()
        for i, (r, s) in enumerate(sample, 1):
            w.writerow({"order": i, "item_id": r["id"], "source": r["source"], "lang": r["lang"],
                        "title": r["title"], "url": r["url"], "stratum": s})


def summary(sample: list[tuple[dict[str, Any], str]]) -> str:
    def table(title: str, c: Counter) -> str:
        return f"{title}: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))

    lines = [f"표본 {len(sample)}건",
             table("층별", Counter(s for _, s in sample)),
             table("소스별", Counter(r["source"] for r, _ in sample)),
             table("언어별", Counter(r["lang"] for r, _ in sample)),
             table("현재 판정", Counter(r["decision_v0"] or "unscored" for r, _ in sample)),
             table("글 카드 relevance", Counter(r["card_relevance"] or "(없음)" for r, _ in sample))]
    return "\n".join(lines)


def main(argv: list[str] | None = None, out=sys.stdout) -> int:
    ap = argparse.ArgumentParser(description="관련성 평가셋 스냅숏·층화 표본")
    ap.add_argument("--from", dest="date_from", default="2026-11-02")
    ap.add_argument("--to", dest="date_to", default="2026-11-15")
    ap.add_argument("-n", "--n", type=int, default=120)
    ap.add_argument("--seed", type=int, default=45)
    ap.add_argument("--name", default="relevance_v1_dev", help="스냅숏 폴더와 todo 파일 이름")
    ap.add_argument("--en-min", type=int, default=30)
    ap.add_argument("--minority", default=None, help="소수 소스(쉼표). 없으면 기간 안 비중 10%% 미만 소스")
    ap.add_argument("--db", type=Path, default=DB_PATH)
    ap.add_argument("--criteria", type=Path, default=CRITERIA)
    ap.add_argument("--seed-labels", type=Path, default=SEED_LABELS)
    ap.add_argument("--snapshots", type=Path, default=SNAPSHOTS_DIR)
    ap.add_argument("--labels-dir", type=Path, default=LABELS_DIR)
    ap.add_argument("--force", action="store_true", help="기존 스냅숏·todo를 다시 만든다")
    a = ap.parse_args(argv)

    snap_dir = a.snapshots / a.name
    snap, meta_path = snap_dir / "items.jsonl", snap_dir / "meta.json"
    todo = a.labels_dir / f"{a.name}.todo.csv"
    if todo.exists() and not a.force:
        print(f"이미 있음: {todo} (다시 뽑으려면 --force)", file=out)
        return 1
    conn = connect_ro(a.db)
    try:
        if snap.exists() and not a.force:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if (meta["from"], meta["to"]) != (a.date_from, a.date_to):
                print(f"스냅숏 {snap}의 기간 {meta['from']}~{meta['to']}이 요청과 다름(--force로 다시 만들기)", file=out)
                return 1
            records = list(load_snapshot(snap).values())
            print(f"기존 스냅숏 사용: {snap} ({len(records)}건)", file=out)
        else:
            records = build_snapshot(conn, a.date_from, a.date_to)
            snap_dir.mkdir(parents=True, exist_ok=True)
            with snap.open("w", encoding="utf-8") as f:
                for r in records:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            meta_path.write_text(json.dumps({
                "from": a.date_from, "to": a.date_to, "date_field": "items.day", "n_items": len(records),
                "created_at": datetime.now(KST).isoformat(timespec="seconds"), "db": "data/trendsit.db(mode=ro)",
                "excludes_channel": "github"}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(f"스냅숏 저장: {snap} ({len(records)}건)", file=out)
        sources = {r[0] for r in conn.execute("SELECT id FROM sources")}
        b_ids = boundary_ids(a.criteria, sources)
        s_ids = seed_ids(conn, a.seed_labels)
    finally:
        conn.close()
    in_period = {r["id"] for r in records}
    print(f"제외: 기준 문서 경계 사례 {len(b_ids)}건(기간 안 {len(b_ids & in_period)}), "
          f"seed 라벨 {len(s_ids)}건(기간 안 {len(s_ids & in_period)})", file=out)
    minority = set(a.minority.split(",")) if a.minority else None
    try:
        sample, warnings = draw(records, a.n, a.seed, b_ids | s_ids, minority=minority, en_min=a.en_min)
    except Shortfall as e:
        print(f"멈춤: {a.date_from}~{a.date_to} 기간으로 층을 채울 수 없음", file=out)
        for p in e.problems:
            print(f"- {p}", file=out)
        print("기간을 넓히려면 --from/--to(스냅숏을 다시 만들려면 --force)", file=out)
        return 2
    write_todo(todo, sample)
    print(f"라벨할 목록: {todo}", file=out)
    print(summary(sample), file=out)
    for w in warnings:
        print(f"주의: {w}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
