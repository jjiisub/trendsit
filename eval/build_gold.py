"""최종 정답 만들기(기획 120 3.5).

    uv run python -m eval.build_gold relevance --split dev
    → eval/labels/relevance_v1_dev.gold.csv + reports/eval/relevance_gold_dev_<날짜>.md

- 우선순위: 사람 라벨 > 세 모델 만장일치. source = human_adjudicated | human_audit | human_direct | llm_unanimous | llm_majority(--accept-majority)
- adjudicate인데 사람이 아직 안 본 건은 gold에서 빼고 개수를 알린다
- 통계: 모델별 사람 대비 TPR·TNR(양성 = k 또는 s), audit 일치율과 Wilson 95% 구간, 모델 간 Fleiss κ와 쌍별 일치
"""

from __future__ import annotations

import argparse
import csv
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .consensus import consensus_path, human_path, human_rows
from .llm_label import read_rows
from .relevance_common import KST, ROOT

REPORTS = ROOT / "reports" / "eval"
GOLD_COLUMNS = ["id", "label", "keyword_ids", "tag", "why", "source", "split"]
POSITIVE = {"relevance": "k", "same_event": "s"}
SOURCE_BY_KIND = {"adjudicate": "human_adjudicated", "audit": "human_audit", "": "human_direct"}


def gold_path(mode: str, split: str) -> Path:
    return consensus_path(mode, split).with_name(f"{mode}_v1_{split}.gold.csv")


def slugs_of(cons: list[dict[str, str]]) -> list[str]:
    return [c[len("label_"):] for c in (cons[0].keys() if cons else []) if c.startswith("label_")]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def fleiss_kappa(items: list[list[str]]) -> float | None:
    """items: 건마다 평가자 라벨 목록(평가자 수 같음). 모두 같은 범주면 None(정의 안 됨)."""
    if not items:
        return None
    n = len(items[0])
    cats = sorted({x for it in items for x in it})
    N = len(items)
    p_j = {c: sum(it.count(c) for it in items) / (N * n) for c in cats}
    P_i = [(sum(it.count(c) ** 2 for c in cats) - n) / (n * (n - 1)) for it in items]
    P_bar = sum(P_i) / N
    P_e = sum(v * v for v in p_j.values())
    if P_e >= 1:
        return None
    return (P_bar - P_e) / (1 - P_e)


def _majority_slug(c: dict[str, str], slugs: list[str]) -> str | None:
    """다수결과 같은 답을 낸 첫 모델. 두 표 이상이 같은 답일 때만(동률·빈 답이면 None)."""
    same = [s for s in slugs if c.get(f"label_{s}") and c.get(f"label_{s}") == c.get("majority")]
    return same[0] if len(same) >= 2 else None


def build(mode: str, split: str, cons_path: Path | None = None, human: Path | None = None,
          accept_majority: bool = False, majority_source: str = "llm_majority"
          ) -> tuple[list[dict[str, str]], dict[str, Any]]:
    cons = read_rows(cons_path or consensus_path(mode, split))
    slugs = slugs_of(cons)
    hum = human_rows(human or human_path(mode), mode, split)
    by_id = {c["id"]: c for c in cons}
    gold: list[dict[str, str]] = []
    pending_adj = pending_audit = 0
    for c in cons:
        h = hum.get(c["id"])
        if h:
            gold.append({"id": c["id"], "label": h["label"], "keyword_ids": h.get("keyword_ids", ""),
                         "tag": h.get("tag", h.get("tags", "")), "why": h.get("why", h.get("reason", "")),
                         "source": SOURCE_BY_KIND.get(h.get("review_kind", ""), "human_direct"), "split": split})
            continue
        if c["unanimous"] != "1" or c["review_kind"] == "adjudicate":
            m = _majority_slug(c, slugs) if accept_majority else None
            if m is None:
                pending_adj += 1
                continue
            # 사용자 결정(2026-11-30): 사람이 아직 안 본 건은 과반(2표 이상) 답을 정답으로 받아들인다
            gold.append({"id": c["id"], "label": c["majority"], "keyword_ids": c.get(f"kw_{m}", ""),
                         "tag": c.get(f"tag_{m}", ""), "why": c.get(f"why_{m}", ""),
                         "source": majority_source, "split": split})
            continue
        if c["unanimous"] == "1":
            pending_audit += c["review_kind"] == "audit"
            first = slugs[0]
            gold.append({"id": c["id"], "label": c["majority"], "keyword_ids": c.get(f"kw_{first}", ""),
                         "tag": c.get(f"tag_{first}", ""), "why": c.get(f"why_{first}", ""),
                         "source": "llm_unanimous", "split": split})
    # 사람 직접 라벨인데 합의 표에 없는 id(표본 밖에서 단 것)도 gold에 넣는다
    for i, h in hum.items():
        if i not in by_id and not h.get("review_kind"):
            gold.append({"id": i, "label": h["label"], "keyword_ids": h.get("keyword_ids", ""),
                         "tag": h.get("tag", h.get("tags", "")), "why": h.get("why", ""),
                         "source": "human_direct", "split": split})
    st = stats(mode, cons, hum, slugs)
    st.update({"gold": len(gold), "pending_adjudicate": pending_adj, "pending_audit": pending_audit,
               "by_source": dict(Counter(g["source"] for g in gold))})
    return gold, st


def stats(mode: str, cons: list[dict[str, str]], hum: dict[str, dict[str, str]], slugs: list[str]) -> dict[str, Any]:
    pos = POSITIVE[mode]
    per_model: dict[str, dict[str, Any]] = {}
    for s in slugs:
        tp = fn = tn = fp = 0
        for c in cons:
            h = hum.get(c["id"])
            m = c.get(f"label_{s}", "")
            if not h or not m:
                continue
            if h["label"] == pos:
                tp += m == pos
                fn += m != pos
            else:
                tn += m != pos
                fp += m == pos
        per_model[s] = {"n": tp + fn + tn + fp, "tp": tp, "fn": fn, "tn": tn, "fp": fp,
                        "tpr": tp / (tp + fn) if tp + fn else None, "tnr": tn / (tn + fp) if tn + fp else None}
    audit = [(c, hum[c["id"]]) for c in cons if c["id"] in hum and hum[c["id"]].get("review_kind") == "audit"]
    a_ok = sum(h["label"] == c["majority"] for c, h in audit)
    full = [[c[f"label_{s}"] for s in slugs] for c in cons if all(c.get(f"label_{s}") for s in slugs)]
    pairs = {}
    for i, a in enumerate(slugs):
        for b in slugs[i + 1:]:
            both = [c for c in cons if c.get(f"label_{a}") and c.get(f"label_{b}")]
            agree = sum(c[f"label_{a}"] == c[f"label_{b}"] for c in both)
            pairs[f"{a}-{b}"] = (agree, len(both))
    return {"per_model": per_model, "audit": (a_ok, len(audit), wilson(a_ok, len(audit))),
            "fleiss": fleiss_kappa(full), "fleiss_n": len(full), "pairwise": pairs,
            "human_n": sum(1 for c in cons if c["id"] in hum)}


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.1%}"


def report(mode: str, split: str, st: dict[str, Any]) -> str:
    pos = POSITIVE[mode]
    a_ok, a_n, (lo, hi) = st["audit"]
    kappa = "-" if st["fleiss"] is None else f"{st['fleiss']:.3f}"
    lines = [f"# {mode} gold {split} ({datetime.now(KST).date().isoformat()})", "",
             f"- gold {st['gold']}건, 출처별 {st['by_source']}",
             f"- 빠진 것: adjudicate 미확인 {st['pending_adjudicate']}건(gold 제외), audit 미확인 {st['pending_audit']}건"
             "(llm_unanimous로 들어감)",
             f"- 사람 라벨이 있는 건 {st['human_n']}", "",
             f"## 모델별 사람 대비 (양성 = `{pos}`)", "",
             "| 모델 | n | TPR | TNR | TP | FN | TN | FP |", "|---|---|---|---|---|---|---|---|"]
    for s, m in st["per_model"].items():
        lines.append(f"| {s} | {m['n']} | {_pct(m['tpr'])} | {_pct(m['tnr'])} | {m['tp']} | {m['fn']} | {m['tn']} | {m['fp']} |")
    lines += ["", "사람 라벨은 adjudicate(모델이 갈린 어려운 건) 쪽으로 몰려 있어 이 수치는 전체 정확도보다 낮게 나온다.", "",
              "## 만장일치 표본(audit)의 사람 일치", "",
              f"- {a_ok}/{a_n} = {_pct(a_ok / a_n if a_n else None)}, Wilson 95% [{lo:.1%}, {hi:.1%}]", "",
              "## 모델 간 일치", "",
              f"- Fleiss κ = {kappa} (세 모델 다 단 {st['fleiss_n']}건)"]
    for k, (agree, n) in st["pairwise"].items():
        lines.append(f"- {k}: {agree}/{n} = {_pct(agree / n if n else None)}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.build_gold")
    ap.add_argument("mode", choices=["relevance", "same_event"])
    ap.add_argument("--split", default="dev")
    ap.add_argument("--consensus", type=Path, default=None)
    ap.add_argument("--human", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--report", type=Path, default=None)
    ap.add_argument("--accept-majority", action="store_true",
                    help="사람이 안 본 갈린 건도 과반(2표 이상) 답을 정답으로(source=llm_majority)")
    ap.add_argument("--majority-source", default="llm_majority",
                    help="과반으로 받아들인 건의 출처 이름. 사용자가 과반 답을 직접 확인했다고 한 경우 human_confirmed_majority")
    a = ap.parse_args(argv)
    gold, st = build(a.mode, a.split, a.consensus, a.human, accept_majority=a.accept_majority,
                     majority_source=a.majority_source)
    out = a.out or gold_path(a.mode, a.split)
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=GOLD_COLUMNS)
        w.writeheader()
        w.writerows(gold)
    text = report(a.mode, a.split, st)
    rep = a.report or REPORTS / f"{a.mode}_gold_{a.split}_{datetime.now(KST).date().isoformat()}.md"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(text, encoding="utf-8")
    print(text)
    print(f"→ {out}, {rep}")
    if st["pending_adjudicate"]:
        print(f"adjudicate 미확인 {st['pending_adjudicate']}건은 gold에서 뺐다")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
