"""LLM 라벨러 시범(기획 120 4장 1): 기준 문서 경계 사례 + relevance_seed.csv로 세 모델을 대조한다.

    uv run python -m eval.llm_trial build      # DB(mode=ro) → eval/snapshots/llm_trial/ 입력·정답
    uv run python -m eval.llm_label relevance --split trial --todo eval/snapshots/llm_trial/relevance.todo.csv \\
        --snapshot eval/snapshots/llm_trial/relevance/items.jsonl
    uv run python -m eval.llm_label same_event --split trial --todo eval/snapshots/llm_trial/same_event.todo.csv \\
        --snapshot eval/snapshots/llm_trial/same_event/pairs.jsonl
    uv run python -m eval.llm_trial compare    # 모델별 일치·만장일치·오답·토큰·비용·전체 예상액

입력은 본문을 담으므로 eval/snapshots/(커밋 안 함)에 둔다. 경계 사례는 이 시범 뒤 평가셋에 쓰지 않는다.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from .llm_label import LLM_DIR, MODELS, SAME_EVENT_CRITERIA, get_mode, out_path, read_rows
from .relevance_common import CRITERIA, LABELS_DIR, ROOT, SNAPSHOTS_DIR, _rows, _section

TRIAL_DIR = SNAPSHOTS_DIR / "llm_trial"
DB = ROOT / "data" / "trendsit.db"
SCALE = {"relevance": 320, "same_event": 230}  # 120 1장 dev+test


def connect_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").strip()).lower()


def item_rec(conn: sqlite3.Connection, item_id: int) -> dict[str, Any] | None:
    r = conn.execute("SELECT i.id, i.source_id, i.channel, i.title, i.url, i.published_at, i.summary_feed, "
                     "t.text AS body FROM items i LEFT JOIN item_texts t ON t.item_id = i.id WHERE i.id = ?",
                     (item_id,)).fetchone()
    if r is None:
        return None
    body = r["body"] or r["summary_feed"] or ""
    return {"id": r["id"], "source": r["source_id"], "channel": r["channel"], "title": r["title"] or "",
            "url": r["url"] or "", "published_at": r["published_at"] or "", "text_head": body[:1000],
            "summary_feed": r["summary_feed"] or ""}


def member_doc(conn: sqlite3.Connection, member: str) -> dict[str, Any]:
    """'it:123' 글 / 'rp:owner/name' 레포(description + README 앞)."""
    if member.startswith("rp:"):
        name = member[3:]
        r = conn.execute("SELECT full_name, description, readme_head, first_seen FROM repos WHERE full_name = ?",
                         (name,)).fetchone()
        if r is None:
            raise SystemExit(f"DB에 없는 레포: {member}")
        return {"id": member, "source": "github_trending", "lang": "en", "title": r["full_name"],
                "url": f"https://github.com/{r['full_name']}", "published_at": r["first_seen"] or "",
                "body": ((r["description"] or "") + "\n" + (r["readme_head"] or "")).strip()}
    rec = item_rec(conn, int(member.split(":", 1)[1]))
    if rec is None:
        raise SystemExit(f"DB에 없는 글: {member}")
    return {"id": member, "source": rec["source"], "lang": "ko" if re.search(r"[가-힣]", rec["title"]) else "en",
            "title": rec["title"], "url": rec["url"], "published_at": rec["published_at"], "body": rec["text_head"]}


def relevance_cases(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """경계 사례 15 + seed 13. 반환: id, expected(k/d), expected_kw_tag, origin, title."""
    out = []
    for r in _rows(_section(CRITERIA.read_text(encoding="utf-8"), r"경계 사례")):
        if r and r[0].isdigit():
            out.append({"id": r[0], "expected": r[3], "expected_detail": r[4], "origin": "boundary", "title": r[2]})
    seed = LABELS_DIR / "relevance_seed.csv"
    with seed.open(encoding="utf-8") as f:
        for s in csv.DictReader(f):
            title = _norm(s["title"])
            hits = [r["id"] for r in conn.execute("SELECT id, title FROM items WHERE source_id = ? ORDER BY id",
                                                  (s["source"],))
                    if title and (_norm(r["title"]) == title or _norm(r["title"]).startswith(title))]
            if not hits:
                print(f"seed 못 찾음: {s['source']} {s['title'][:40]}")
                continue
            out.append({"id": str(hits[0]), "expected": "k" if s["expected"] == "keep" else "d",
                        "expected_detail": s["why"], "origin": "seed", "title": s["title"]})
    return out


def same_event_cases() -> list[dict[str, str]]:
    out = []
    for r in _rows(_section(SAME_EVENT_CRITERIA.read_text(encoding="utf-8"), r"경계 사례")):
        if len(r) >= 7 and r[0].startswith("2026-W"):
            a, b = sorted([r[1], r[2]])
            out.append({"id": f"{r[0]}__{a}__{b}", "week": r[0], "a": a, "b": b, "expected": r[5],
                        "expected_detail": r[6], "origin": "boundary", "title": f"{r[3]} / {r[4]}"})
    return out


def build(db: Path = DB, out: Path = TRIAL_DIR) -> None:
    conn = connect_ro(db)
    rel = relevance_cases(conn)
    (out / "relevance").mkdir(parents=True, exist_ok=True)
    with (out / "relevance" / "items.jsonl").open("w", encoding="utf-8") as f:
        for c in rel:
            f.write(json.dumps(item_rec(conn, int(c["id"])), ensure_ascii=False) + "\n")
    with (out / "relevance.todo.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["order", "item_id"])
        w.writerows([(i + 1, c["id"]) for i, c in enumerate(rel)])
    se = same_event_cases()
    (out / "same_event").mkdir(parents=True, exist_ok=True)
    with (out / "same_event" / "pairs.jsonl").open("w", encoding="utf-8") as f:
        for c in se:
            f.write(json.dumps({"pair_id": c["id"], "week": c["week"], "a": member_doc(conn, c["a"]),
                                "b": member_doc(conn, c["b"])}, ensure_ascii=False) + "\n")
    with (out / "same_event.todo.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["order", "pair_id", "week", "a", "b"])
        w.writerows([(i + 1, c["id"], c["week"], c["a"], c["b"]) for i, c in enumerate(se)])
    for name, cases in (("relevance", rel), ("same_event", se)):
        with (out / f"{name}.expected.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["id", "expected", "expected_detail", "origin", "title"],
                               extrasaction="ignore")
            w.writeheader()
            w.writerows(cases)
    print(f"관련성 {len(rel)}건(경계 {sum(c['origin'] == 'boundary' for c in rel)}, seed "
          f"{sum(c['origin'] == 'seed' for c in rel)}), 묶기 {len(se)}쌍 → {out}")


def compare(mode_name: str, out_dir: Path = LLM_DIR, trial: Path = TRIAL_DIR, slugs: tuple[str, ...] = ("opus", "gemini", "gpt")) -> None:
    mode = get_mode(mode_name)
    ph = mode.prompt_hash
    with (trial / f"{mode_name}.expected.csv").open(encoding="utf-8") as f:
        exp = list(csv.DictReader(f))
    labels: dict[str, dict[str, dict[str, str]]] = {}
    for s in slugs:
        rows = [r for r in read_rows(out_path(out_dir, mode_name, "trial", s)) if r["prompt_hash"] == ph and r["label"]]
        labels[s] = {r["id"]: r for r in rows}
    print(f"## {mode_name} (prompt_hash {ph}, {len(exp)}건)")
    for origin in sorted({e["origin"] for e in exp}):
        sub = [e for e in exp if e["origin"] == origin]
        cells = []
        for s in slugs:
            got = [e for e in sub if e["id"] in labels[s]]
            ok = sum(labels[s][e["id"]]["label"] == e["expected"] for e in got)
            cells.append(f"{s} {ok}/{len(got)}")
        print(f"- {origin} {len(sub)}건: " + ", ".join(cells))
    full = [e for e in exp if all(e["id"] in labels[s] for s in slugs)]
    unan = [e for e in full if len({labels[s][e["id"]]["label"] for s in slugs}) == 1]
    unan_ok = sum(labels[slugs[0]][e["id"]]["label"] == e["expected"] for e in unan)
    print(f"- 만장일치 {len(unan)}/{len(full)} ({len(unan) / max(1, len(full)):.0%}), 그중 정답 {unan_ok}")
    maj_ok = 0
    for e in full:
        c = Counter(labels[s][e["id"]]["label"] for s in slugs).most_common(1)[0][0]
        maj_ok += c == e["expected"]
    print(f"- 다수결 정답 {maj_ok}/{len(full)}")
    print("- 오답:")
    for e in exp:
        wrong = [s for s in slugs if e["id"] in labels[s] and labels[s][e["id"]]["label"] != e["expected"]]
        if wrong:
            print(f"  · {e['id']} [{e['origin']}] {e['title'][:50]} — 정답 {e['expected']} ({e['expected_detail'][:40]})")
            for s in wrong:
                r = labels[s][e["id"]]
                print(f"      {s}: {r['label']} kw={r['keyword_ids']} tag={r['tag']} — {r['why'][:110]}")
    # 토큰·비용(_calls.jsonl, 이 prompt_hash, 성공 건)
    calls = [json.loads(x) for x in (out_dir / "_calls.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    calls = [c for c in calls if c["mode"] == mode_name and c["split"] == "trial" and c["prompt_hash"] == ph]
    print("- 건당 평균(이 프롬프트):")
    total = 0.0
    for s in slugs:
        cs = [c for c in calls if c["slug"] == s]
        if not cs:
            continue
        n = len(cs)
        tin = sum(c["tokens_in"] for c in cs) / n
        tout = sum(c["tokens_out"] for c in cs) / n
        cost = sum(c["cost_usd"] for c in cs) / n
        errs = sum(not c["ok"] for c in cs)
        total += cost
        print(f"  · {s}({MODELS[s].route}): 호출 {n}(오류 {errs}) 입력 {tin:.0f} 출력 {tout:.0f} 토큰, "
              f"${cost:.5f}/건 → {SCALE[mode_name]}건 ${cost * SCALE[mode_name]:.2f}")
    print(f"  · 세 모델 합 ${total:.5f}/건 → {SCALE[mode_name]}건 ${total * SCALE[mode_name]:.2f}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.llm_trial")
    ap.add_argument("cmd", choices=["build", "compare"])
    ap.add_argument("--mode", choices=["relevance", "same_event", "both"], default="both")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        build()
    else:
        for m in (["relevance", "same_event"] if a.mode == "both" else [a.mode]):
            compare(m)
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
