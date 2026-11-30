"""세 모델 라벨의 합의와 사람 확인 대상 고르기(기획 120 3.3).

    uv run python -m eval.consensus relevance --split dev [--models opus,gemini,gpt]
    → eval/labels/relevance_v1_dev.consensus.csv

- 입력: todo CSV(순서·대상 id) + eval/labels/llm/<mode>_<split>__<slug>.csv. 모델 CSV에 같은 id가 여러 줄이면 라벨이 있는 마지막 줄
- review_kind: adjudicate(만장일치 아님 — 모델 라벨이 빠진 것 포함 — 또는 unsure 2표 이상)
  / audit(만장일치 중 무작위 20%, 최소 30건, 다수결 라벨별로 고르게, seed 고정) / 빈칸(사람 안 봄)
- 사람이 처음부터 단 라벨(사람 라벨 파일, review_kind 빈칸)이 있는 id는 확인 대상에서 뺀다(빈칸)
"""

from __future__ import annotations

import argparse
import csv
import math
import random
from collections import Counter
from pathlib import Path

from .llm_label import LLM_DIR, MODELS, default_paths, out_path, read_rows, read_todo_ids
from .relevance_common import LABELS_DIR

SEED = 120
AUDIT_FRAC = 0.20
AUDIT_MIN = 30
HUMAN_LABELERS = {"", "human", "사람", "user", "사용자"}
ID_FIELD = {"relevance": "item_id", "same_event": "pair_id"}


def consensus_path(mode: str, split: str) -> Path:
    return LABELS_DIR / f"{mode}_v1_{split}.consensus.csv"


def human_path(mode: str) -> Path:
    return LABELS_DIR / f"{mode}_v1.csv"


def human_rows(path: Path, mode: str, split: str) -> dict[str, dict[str, str]]:
    """id → 사람 라벨 줄(그 split, 재라벨 아님, 사람 labeler, label 있음). 같은 id가 여러 줄이면 마지막."""
    out: dict[str, dict[str, str]] = {}
    for r in read_rows(path):
        if (r.get("split") == split and not r.get("relabel_of") and r.get("label")
                and (r.get("labeler") or "").strip().lower() in HUMAN_LABELERS):
            out[r[ID_FIELD[mode]]] = r
    return out


def model_labels(out_dir: Path, mode: str, split: str, slug: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for r in read_rows(out_path(out_dir, mode, split, slug)):
        if r.get("label"):
            out[r["id"]] = r
    return out


def pick_audit(unanimous: dict[str, str], frac: float = AUDIT_FRAC, minimum: int = AUDIT_MIN,
               seed: int = SEED) -> set[str]:
    """unanimous: id → 다수결 라벨. 목표 수 = max(ceil(frac·n), min(minimum, n)), 라벨별로 같은 수(모자라면 다른 라벨로)."""
    n = len(unanimous)
    target = min(n, max(math.ceil(frac * n), min(minimum, n)))
    by_label: dict[str, list[str]] = {}
    for i, lab in unanimous.items():
        by_label.setdefault(lab, []).append(i)
    labels = sorted(by_label)
    quota = {lab: 0 for lab in labels}
    left = target
    # 라벨마다 돌아가며 한 자리씩(그 라벨이 다 찼으면 건너뜀)
    while left > 0:
        moved = False
        for lab in labels:
            if left and quota[lab] < len(by_label[lab]):
                quota[lab] += 1
                left -= 1
                moved = True
        if not moved:
            break
    rng = random.Random(seed)
    picked: set[str] = set()
    for lab in labels:
        picked |= set(rng.sample(sorted(by_label[lab]), quota[lab]))
    return picked


def build(mode: str, split: str, slugs: list[str], todo: Path | None = None, out_dir: Path = LLM_DIR,
          human: Path | None = None, seed: int = SEED) -> tuple[list[dict[str, str]], dict[str, int]]:
    todo = todo or default_paths(mode, split)[0]
    ids = read_todo_ids(todo, ID_FIELD[mode])
    labels = {s: model_labels(out_dir, mode, split, s) for s in slugs}
    direct = {i for i, r in human_rows(human or human_path(mode), mode, split).items() if not r.get("review_kind")}
    rows: list[dict[str, str]] = []
    unanimous_for_audit: dict[str, str] = {}
    for i in ids:
        got = {s: labels[s][i] for s in slugs if i in labels[s]}
        votes = [got[s]["label"] for s in slugs if s in got]
        c = Counter(votes)
        top, top_n = (c.most_common(1)[0] if c else ("", 0))
        majority = top if top_n * 2 > len(slugs) else ""
        unanimous = len(got) == len(slugs) and len(c) == 1
        n_unsure = sum(got[s].get("unsure") == "1" for s in got)
        if i in direct:
            kind = ""
        elif not unanimous or n_unsure >= 2:
            kind = "adjudicate"
        else:
            kind = "?"  # 아래에서 audit 또는 빈칸
            unanimous_for_audit[i] = majority
        row = {"id": i, "votes": ";".join(f"{s}={got[s]['label'] if s in got else ''}" for s in slugs),
               "majority": majority, "unanimous": "1" if unanimous else "0", "n_unsure": str(n_unsure),
               "review_kind": kind}
        for s in slugs:
            r = got.get(s, {})
            row.update({f"label_{s}": r.get("label", ""), f"kw_{s}": r.get("keyword_ids", ""),
                        f"tag_{s}": r.get("tag", ""), f"why_{s}": r.get("why", "")})
        rows.append(row)
    audit = pick_audit(unanimous_for_audit, seed=seed)
    for row in rows:
        if row["review_kind"] == "?":
            row["review_kind"] = "audit" if row["id"] in audit else ""
    stats = {"total": len(rows), "unanimous": sum(r["unanimous"] == "1" for r in rows),
             "adjudicate": sum(r["review_kind"] == "adjudicate" for r in rows),
             "audit": sum(r["review_kind"] == "audit" for r in rows), "human_direct": len(direct & set(ids)),
             "missing": sum(any(r[f"label_{s}"] == "" for s in slugs) for r in rows)}
    return rows, stats


def columns(slugs: list[str]) -> list[str]:
    cols = ["id", "votes", "majority", "unanimous", "n_unsure", "review_kind"]
    for s in slugs:
        cols += [f"label_{s}", f"kw_{s}", f"tag_{s}", f"why_{s}"]
    return cols


def write(path: Path, rows: list[dict[str, str]], slugs: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns(slugs))
        w.writeheader()
        w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.consensus")
    ap.add_argument("mode", choices=["relevance", "same_event"])
    ap.add_argument("--split", default="dev")
    ap.add_argument("--models", default="opus,gemini,gpt")
    ap.add_argument("--todo", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, default=LLM_DIR, help="모델 CSV 폴더")
    ap.add_argument("--human", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    slugs = [s.strip() for s in a.models.split(",") if s.strip()]
    if any(s not in MODELS for s in slugs):
        raise SystemExit(f"모르는 모델: {slugs}")
    rows, st = build(a.mode, a.split, slugs, a.todo, a.out_dir, a.human)
    out = a.out or consensus_path(a.mode, a.split)
    write(out, rows, slugs)
    print(f"{out}: {st['total']}건 · 만장일치 {st['unanimous']} · adjudicate {st['adjudicate']} · audit {st['audit']} "
          f"· 사람 직접 라벨(확인 제외) {st['human_direct']} · 모델 라벨 빠짐 {st['missing']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
