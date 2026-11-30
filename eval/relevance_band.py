"""관련 글이 편집장 입력(묶음 점수 상위 max_candidates) 구간까지 가는가(기획 121 R 후속 1). DB는 읽기만, LLM·로컬 추론 없음.

    uv run python -m eval.relevance_band --gold <gold.csv> --judge base_all          # 판정 결과: relevance_judge_run 이름

- 주마다 마지막 weekly run의 묶음(clusters·cluster_items)과 저장된 점수를 쓴다. 지금 구조 = 저장된 점수 그대로
- 바꾼 구조는 묶음 구성은 그대로 두고 구성원 등급만 바꿔 점수를 다시 계산한다(cluster.score와 같은 식).
  저장 점수의 자릿수로 근거 수 항(min(근거, 9))을 되살린다. 판정 drop인 글 구성원은 뺀다. 새로 keep된 글(카드·묶음 없음)은
  혼자인 묶음으로 넣는다(근거 수 1로 가정). 영상·레포 구성원의 등급은 원래 묶음 최고 등급(글 구성원이 그 등급을 갖지 않을 때) 또는 mid
- 동점은 cluster_id 순(운영은 관심 유사도로 깨지만 저장돼 있지 않다)
- 구성: card(지금) / judge(keep = high) / judge_card(keep이면 카드 등급, 카드 없으면 mid)
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from trendsit.core import config

from .relevance_bench import DATA, load_gold
from .relevance_judge_run import OUT, keep_of, load

DB = Path.home() / "Claude" / "projects" / "trendsit" / "data" / "trendsit.db"
RANK = {"high": 0, "mid": 1, "low": 2}


def week_clusters(conn: sqlite3.Connection, week: str) -> tuple[str, list[dict[str, Any]]]:
    run = conn.execute("SELECT run_id FROM clusters WHERE week=? ORDER BY run_id DESC LIMIT 1", (week,)).fetchone()[0]
    out = []
    for cid, score, body in conn.execute("SELECT id, score, body_json FROM clusters WHERE run_id=? ORDER BY id", (run,)):
        if json.loads(body or "{}").get("repo_only"):
            continue
        ms = [(m, ch) for m, ch in conn.execute("SELECT member, channel FROM cluster_items WHERE cluster_id=?", (cid,))]
        out.append({"id": cid, "score": score or 0.0, "members": ms})
    return run, out


def decode(score: float) -> tuple[int, int, int, int]:
    s = int(round(score))
    return s // 1000, (s % 1000) // 100, (s % 100) // 10, s % 10


def card_grades(conn: sqlite3.Connection) -> dict[int, str]:
    return {i: json.loads(c).get("relevance", "low")
            for i, c in conn.execute("SELECT item_id, card_json FROM item_cards WHERE version=1")}


def rescore(clusters: list[dict[str, Any]], grade_of: Any, new_items: list[int]) -> list[tuple[float, int, list[str]]]:
    """(점수, cluster_id, 구성원) 목록. grade_of(item_id) → high/mid/low 또는 None(빼기)."""
    out = []
    for c in clusters:
        a, _b, _c, d = decode(c["score"])
        orig_best = 3 - a
        texts = [int(m[3:]) for m, ch in c["members"] if ch == "text"]
        tg = {i: grade_of(i) for i in texts}
        others = [(m, ch) for m, ch in c["members"] if ch != "text"]
        grades = [RANK[g] for g in tg.values() if g]
        text_has_best = any(RANK.get(g) == orig_best for g in tg.values() if g is not None)
        for _m, _ch in others:
            grades.append(orig_best if not text_has_best else 1)
        if not grades:
            continue
        kept = [f"it:{i}" for i, g in tg.items() if g] + [m for m, _ in others]
        best = min(grades)
        n_best = sum(g == best for g in grades)
        chans = len({"text" for g in tg.values() if g} | {ch for _, ch in others})
        out.append(((3 - best) * 1000 + min(n_best, 9) * 100 + chans * 10 + d, c["id"], kept))
    for k, i in enumerate(new_items):
        g = grade_of(i)
        if g:
            out.append(((3 - RANK[g]) * 1000 + 100 + 10 + 1, 10**9 + k, [f"it:{i}"]))
    return out


def top(scored: list[tuple[float, int, list[str]]], n: int) -> set[str]:
    return {m for _s, _c, ms in sorted(scored, key=lambda x: (-x[0], x[1]))[:n] for m in ms}


def main(argv: list[str] | None = None, out: Any = sys.stdout) -> int:
    ap = argparse.ArgumentParser(description="관련 글이 편집장 입력 구간까지 가는가")
    ap.add_argument("--gold", type=Path, required=True)
    ap.add_argument("--judge", required=True, help="relevance_judge_run 결과 이름(--items all 권장)")
    ap.add_argument("--weeks", default="2026-W45,2026-W46")
    ap.add_argument("--caps", default="30,40,60", help="상한을 바꿔 본 값(쉼표)")
    ap.add_argument("--db", type=Path, default=DB)
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--out-dir", type=Path, default=OUT)
    a = ap.parse_args(argv)
    conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    gold = load_gold(a.gold)
    jr = load(a.judge, a.out_dir)
    cards = card_grades(conn)
    n_cand = config.load("brief.yaml").select.max_candidates
    week_of = dict(conn.execute("SELECT id, week FROM items WHERE week IN ({})".format(",".join("?" * len(a.weeks.split(",")))),
                                a.weeks.split(",")))
    clustered: set[int] = set()
    weeks = {}
    for w in a.weeks.split(","):
        run, cl = week_clusters(conn, w)
        weeks[w] = (run, cl)
        clustered |= {int(m[3:]) for c in cl for m, ch in c["members"] if ch == "text"}

    def jkeep(i: int) -> bool:
        return i in jr and keep_of(jr[i])

    schemes = {
        "card(지금)": lambda i: cards.get(i) if i in clustered else None,
        "judge(keep=high)": lambda i: "high" if jkeep(i) else None,
        "judge_card(keep이면 카드 등급)": lambda i: (cards.get(i) or "mid") if jkeep(i) else None,
    }
    caps = [n_cand, *[int(x) for x in a.caps.split(",") if x]]
    L = [f"편집장 입력 상한 {n_cand}개, 주 {a.weeks}(run {', '.join(r for r, _ in weeks.values())})", "",
         "| 구성 | 정답 k 중 입력 구간 | 그중 새로 keep된 글 | 묶음엔 있으나 구간 밖 | 판정 drop·그물 밖(지금 구조는 카드 없음) | 입력 구간 구성원 중 정답 d(라벨된 것) | 입력 구간 글 수 | "
         + " | ".join(f"상한 {c}개일 때 k 비율" for c in caps[1:]) + " |",
         "|---|---|---|---|---|---|---|" + "---|" * len(caps[1:])]
    for name, grade_of in schemes.items():
        band: set[str] = set()
        allc: set[str] = set()
        bands = {c: set() for c in caps[1:]}
        for _w, (_run, cl) in weeks.items():
            new = [] if name.startswith("card") else sorted(i for i in jr if jkeep(i) and i not in clustered
                                                               and week_of.get(i) == _w)
            sc = ([(c["score"], c["id"], [m for m, _ in c["members"]]) for c in cl] if name.startswith("card")
                  else rescore(cl, grade_of, new))
            band |= top(sc, n_cand)
            for cap in bands:
                bands[cap] |= top(sc, cap)
            allc |= {m for _s, _c, ms in sc for m in ms}
        ks = [i for i in gold if gold[i] and i in week_of]
        c = Counter()
        for i in ks:
            k = f"it:{i}"
            if k in band:
                c["band"] += 1
            elif k in allc:
                c["out"] += 1
            elif grade_of(i) is None:
                c["dropped"] += 1
            else:
                c["nocard"] += 1
        new_in = sum(1 for i in ks if f"it:{i}" in band and i not in clustered)
        more = " | ".join(f"{sum(f'it:{i}' in b for i in ks) / len(ks):.0%}" for b in bands.values())
        band_text = [int(m[3:]) for m in band if m.startswith("it:")]
        d_in = sum(1 for i in band_text if i in gold and not gold[i])
        lab = sum(1 for i in band_text if i in gold)
        L.append(f"| {name} | {c['band']}/{len(ks)} ({c['band'] / len(ks):.0%}) | {new_in} | {c['out']} | "
                 f"{c['dropped'] + c['nocard']} | {d_in}/{lab} | {len(band_text)} | {more} |")
    print("\n".join(L), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
