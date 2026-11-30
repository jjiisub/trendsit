"""관련성 라벨로 현재 판정기를 채점한다(LLM 호출 없음).

    uv run python -m eval.score_relevance            # relevance_v1.csv + relevance_v1_dev 스냅숏 → reports/eval/

판정기:
- filter: 현재 필터 decision(item_relevance). keep이면 keep. 판정이 없는 글(unscored)은 drop으로 센다
  (summarize가 item_relevance keep만 카드로 보내므로 파이프라인에서 실제로 걸러진 것과 같다)
- card_high: 글 카드 v1 relevance가 high면 keep / card_high_mid: high 또는 mid면 keep.
  글 카드가 없는 글(필터 탈락분 등)은 drop으로 센다. 카드가 있는 글만으로 낸 수치를 따로 적는다
양성 = 사람 라벨 k. 사람 라벨만 쓴다(labeler 칸이 있는 줄, 재라벨 줄 relabel_of 제외)
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .relevance_common import KST, LABELS_DIR, ROOT, SNAPSHOTS_DIR, load_snapshot

REPORTS = ROOT / "reports" / "eval"


def pred_filter(rec: dict[str, Any]) -> bool:
    return rec.get("decision_v0") == "keep"


def pred_card_high(rec: dict[str, Any]) -> bool:
    return rec.get("card_relevance") == "high"


def pred_card_high_mid(rec: dict[str, Any]) -> bool:
    return rec.get("card_relevance") in ("high", "mid")


JUDGES = [("filter", "현재 필터 decision", pred_filter),
          ("card_high", "글 카드 relevance high만 keep", pred_card_high),
          ("card_high_mid", "글 카드 relevance high+mid keep", pred_card_high_mid)]


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def metrics(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    """pairs = (사람 keep, 판정 keep)."""
    tp = sum(g and p for g, p in pairs)
    fp = sum(not g and p for g, p in pairs)
    fn = sum(g and not p for g, p in pairs)
    tn = sum(not g and not p for g, p in pairs)
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else (0.0 if prec == 0 or rec == 0 else None)
    return {"n": len(pairs), "tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": prec, "recall": rec, "f1": f1,
            "accuracy": (tp + tn) / len(pairs) if pairs else None,
            "precision_ci": wilson(tp, tp + fp), "recall_ci": wilson(tp, tp + fn)}


def load_labels(path: Path, split: str | None) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    out = [r for r in rows if not r.get("relabel_of") and not r.get("labeler")
           and (split is None or r.get("split") == split) and r.get("label") in ("k", "d")]
    last = {r["item_id"]: r for r in out}  # 같은 글이 두 번이면 나중 것
    return list(last.values())


def _f(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


def _ci(ci: tuple[float, float] | None) -> str:
    return "" if ci is None else f"[{ci[0]:.2f}, {ci[1]:.2f}]"


def _row(name: str, m: dict[str, Any]) -> str:
    return (f"| {name} | {m['n']} | {m['tp']} | {m['fp']} | {m['fn']} | {m['tn']} | {_f(m['precision'])} "
            f"{_ci(m['precision_ci'])} | {_f(m['recall'])} {_ci(m['recall_ci'])} | {_f(m['f1'])} |")


HEAD = ("| 묶음 | n | TP | FP | FN | TN | 정밀도 [95% Wilson] | 재현율 [95% Wilson] | F1 |\n"
        "|---|---|---|---|---|---|---|---|---|")


def score(labels: list[dict[str, str]], snap: dict[int, dict[str, Any]]) -> dict[str, Any]:
    items = []
    missing = []
    for r in labels:
        rec = snap.get(int(r["item_id"]))
        if rec is None:
            missing.append(r["item_id"])
            continue
        items.append((r, rec))
    res: dict[str, Any] = {"n": len(items), "missing": missing, "judges": {}}
    for key, _, fn in JUDGES:
        def pairs(sel: list[tuple[dict[str, str], dict[str, Any]]], fn: Any = fn) -> list[tuple[bool, bool]]:
            return [(r["label"] == "k", fn(rec)) for r, rec in sel]

        j: dict[str, Any] = {"all": metrics(pairs(items)),
                             "random": metrics(pairs([x for x in items if x[0].get("stratum") == "random"]))}
        for dim, get in (("source", lambda x: x[1]["source"]), ("lang", lambda x: x[1]["lang"]),
                         ("stratum", lambda x: x[0].get("stratum") or "-")):
            groups: dict[str, list] = {}
            for x in items:
                groups.setdefault(get(x), []).append(x)
            j[dim] = {g: metrics(pairs(v)) for g, v in sorted(groups.items())}
        if key.startswith("card"):
            carded = [x for x in items if x[1].get("card_relevance")]
            j["carded_only"] = metrics(pairs(carded))
        j["errors"] = [(("FP" if fn(rec) else "FN"), r, rec) for r, rec in items if (r["label"] == "k") != fn(rec)]
        res["judges"][key] = j
    res["no_card"] = Counter(r["label"] for r, rec in items if not rec.get("card_relevance"))
    res["unscored"] = Counter(r["label"] for r, rec in items if not rec.get("decision_v0"))
    res["strata"] = Counter(r.get("stratum") or "-" for r, _ in items)
    res["labels"] = Counter(r["label"] for r, _ in items)
    return res


def render(res: dict[str, Any], labels_path: Path, snap_path: Path, today: str) -> str:
    L = [f"# 관련성 판정기 기준선 채점 ({today})", "",
         f"- 라벨: `{labels_path.relative_to(ROOT) if labels_path.is_relative_to(ROOT) else labels_path}` "
         f"사람 라벨 {res['n']}건(k {res['labels']['k']} · d {res['labels']['d']}), "
         f"스냅숏 `{snap_path.relative_to(ROOT) if snap_path.is_relative_to(ROOT) else snap_path}`",
         "- **층화 표본이다.** 경계 띠·탈락분·제외어 탈락분·소수 소스를 일부러 많이 담았으므로 전체 수치는 "
         "실제 수집물의 비율과 다르다(층마다 뽑힌 비율이 달라 가중되지 않은 값). 실제 분포 추정은 "
         "아래 '랜덤 층만' 수치를 본다(건수가 적어 구간이 넓다)",
         "- 층별 건수: " + ", ".join(f"{k} {v}" for k, v in sorted(res["strata"].items())),
         "- 양성 = 사람 라벨 k. 정밀도·재현율 옆 괄호는 Wilson 95% 구간",
         f"- filter: 현재 필터 판정이 없는 글(unscored) {sum(res['unscored'].values())}건"
         f"(k {res['unscored']['k']} · d {res['unscored']['d']})은 drop으로 셌다(파이프라인에서 카드로 가지 않음)",
         f"- card_*: 글 카드가 없는 글 {sum(res['no_card'].values())}건(k {res['no_card']['k']} · "
         f"d {res['no_card']['d']})은 drop으로 셌다. 카드는 필터 keep 글에만 만들어지므로 card_* = 필터 keep ∧ 카드 기준이다. "
         "카드 있는 글만의 수치는 각 판정기 절에 따로 적는다"]
    if res["missing"]:
        L.append(f"- 스냅숏에 없어 뺀 라벨 {len(res['missing'])}건: {', '.join(res['missing'][:20])}")
    L += ["", "## 요약", "", HEAD]
    for key, _, _ in JUDGES:
        L.append(_row(f"{key} 전체", res["judges"][key]["all"]))
    for key, _, _ in JUDGES:
        L.append(_row(f"{key} 랜덤 층만", res["judges"][key]["random"]))
    for key, desc, _ in JUDGES:
        j = res["judges"][key]
        m = j["all"]
        L += ["", f"## {key}: {desc}", "",
              "혼동 행렬(행 = 사람, 열 = 판정)", "",
              "| | 판정 keep | 판정 drop |", "|---|---|---|",
              f"| 사람 k | {m['tp']} | {m['fn']} |", f"| 사람 d | {m['fp']} | {m['tn']} |", "",
              f"정확도 {_f(m['accuracy'])}", ""]
        if "carded_only" in j:
            L += ["카드 있는 글만", "", HEAD, _row("카드 있는 글", j["carded_only"]), ""]
        for dim, title in (("stratum", "층별"), ("source", "소스별"), ("lang", "언어별")):
            L += [f"{title}", "", HEAD] + [_row(g, mm) for g, mm in j[dim].items()] + [""]
        L += [f"틀린 항목 {len(j['errors'])}건", "",
              "| 종류 | id | 소스 | 층 | 제목 | 사람 이유 | 판정 근거 |", "|---|---|---|---|---|---|---|"]
        for kind, r, rec in sorted(j["errors"], key=lambda e: (e[0], int(e[1]["item_id"]))):
            if key == "filter":
                basis = f"{rec.get('reason_v0')} {rec.get('score_v0') if rec.get('score_v0') is not None else ''}"
            else:
                basis = f"{rec.get('card_relevance') or '카드 없음'}: {rec.get('card_relevance_reason', '')}"
            cells = [kind, r["item_id"], rec["source"], r.get("stratum", ""), rec["title"],
                     f"{r['label']} {r.get('keyword_ids') or r.get('tag') or ''} · {r.get('why', '')}", basis.strip()]
            L.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
    return "\n".join(L) + "\n"


def console(res: dict[str, Any]) -> str:
    lines = [f"사람 라벨 {res['n']}건(층화 표본: 전체 수치는 실제 비율과 다름, 랜덤 층만 수치를 따로 본다)"]
    for scope in ("all", "random"):
        for key, _, _ in JUDGES:
            m = res["judges"][key][scope]
            lines.append(f"{key:<14} {'전체' if scope == 'all' else '랜덤만'} n={m['n']:<4} "
                         f"P={_f(m['precision'])} {_ci(m['precision_ci'])}  R={_f(m['recall'])} "
                         f"{_ci(m['recall_ci'])}  F1={_f(m['f1'])}  TP {m['tp']} FP {m['fp']} FN {m['fn']} TN {m['tn']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None, out=sys.stdout) -> int:
    ap = argparse.ArgumentParser(description="관련성 판정기 채점")
    ap.add_argument("--labels", type=Path, default=LABELS_DIR / "relevance_v1.csv")
    ap.add_argument("--snapshot", type=Path, default=SNAPSHOTS_DIR / "relevance_v1_dev" / "items.jsonl")
    ap.add_argument("--split", default="dev", help="all이면 모든 split")
    ap.add_argument("--out", type=Path, default=None, help="리포트 경로(기본 reports/eval/relevance_baseline_<날짜>.md)")
    a = ap.parse_args(argv)
    for p in (a.labels, a.snapshot):
        if not p.exists():
            print(f"없음: {p}", file=out)
            return 1
    labels = load_labels(a.labels, None if a.split == "all" else a.split)
    if not labels:
        print(f"사람 라벨 없음: {a.labels}", file=out)
        return 1
    res = score(labels, load_snapshot(a.snapshot))
    today = datetime.now(KST).date().isoformat()
    report = a.out or REPORTS / f"relevance_baseline_{today}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(render(res, a.labels.resolve(), a.snapshot.resolve(), today), encoding="utf-8")
    print(console(res), file=out)
    print(f"리포트: {report}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
