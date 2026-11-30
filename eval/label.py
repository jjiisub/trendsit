"""사람 라벨 CLI(터미널). 지금은 관련성 하나.

    uv run python -m eval.label relevance            # eval/labels/relevance_v1_dev.todo.csv → relevance_v1.csv

- 한 건씩 제목·소스·날짜·언어·본문 앞 300자(없으면 피드 요약)·URL만 보여 준다. 점수·필터 결정·글 카드 relevance·층은 가린다
- 입력: k(keep → 키워드 번호) / d(drop → tag 번호, 건너뛰기 가능) → 이유 한 줄(필수, 끝에 ? 허용)
  u 직전 건 되돌리기, s 건너뛰고 나중에, q 저장하고 종료, o URL 열기, h 기준 요약
- 건마다 바로 CSV에 쓴다(중단돼도 남음). 다시 실행하면 안 한 것부터 이어 간다
- 키워드 id는 config/keywords.yaml, tag는 기준 문서에서 실행 시점에 읽는다
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import sys
import time
import webbrowser
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from .relevance_common import (
    CRITERIA,
    KEYWORDS,
    KST,
    LABEL_COLUMNS,
    LABELS_DIR,
    SNAPSHOTS_DIR,
    criteria_version,
    drop_tags,
    keyword_help,
    keyword_ids,
    load_snapshot,
    wrap,
)

BODY_CHARS = 300
UNSURE_LIMIT = 0.20
EVERY = 20


class Quit(Exception):
    pass


class IO:
    """입력·출력. 터미널이면 input()(한글 지우기를 터미널에 맡김), 아니면 줄 단위 스트림(테스트)."""

    def __init__(self, inp: TextIO | None, out: TextIO | None, width: int | None):
        self.inp, self.out = inp, out or sys.stdout
        self.width = width or shutil.get_terminal_size((80, 24)).columns

    def say(self, text: str = "", indent: str = "") -> None:
        for line in wrap(text, self.width, indent):
            print(line, file=self.out)
        self.out.flush()

    def ask(self, prompt: str) -> str:
        try:
            if self.inp is None:
                return input(prompt).strip()
            self.out.write(prompt)
            self.out.flush()
            line = self.inp.readline()
        except (EOFError, KeyboardInterrupt) as e:
            raise Quit from e
        if line == "":
            raise Quit
        return line.strip()


def read_labels(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _is_done_row(r: dict[str, str], split: str) -> bool:
    return r.get("split") == split and not r.get("relabel_of") and not r.get("labeler")


def append_label(path: Path, row: dict[str, Any]) -> None:
    new = not path.exists() or path.stat().st_size == 0
    fields = LABEL_COLUMNS
    if not new:  # 이미 있는 파일은 그 머리 줄 열 순서대로 붙인다(열이 늘거나 줄어든 옛 파일도 어긋나지 않게)
        with path.open(encoding="utf-8", newline="") as f:
            fields = next(csv.reader(f), None) or LABEL_COLUMNS
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow(row)
        f.flush()
        os.fsync(f.fileno())


def remove_last(path: Path, item_id: str, split: str) -> bool:
    """이 세션에서 쓴 item_id의 마지막 줄을 지운다(다른 줄은 그대로 다시 쓴다)."""
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or LABEL_COLUMNS
        rows = list(reader)
    for i in range(len(rows) - 1, -1, -1):
        if rows[i]["item_id"] == item_id and _is_done_row(rows[i], split):
            del rows[i]
            tmp = path.with_suffix(path.suffix + ".tmp")
            with tmp.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return True
    return False


def _date(published_at: str) -> str:
    try:
        return datetime.fromisoformat(published_at).astimezone(KST).date().isoformat()
    except ValueError:
        return published_at[:10]


def _pick(text: str, n: int) -> list[int] | None:
    """'3 1' / '3,1' → [2, 0](0부터). 범위 밖·숫자 아님이면 None. 중복은 처음 것만."""
    parts = [p for p in re.split(r"[\s,]+", text) if p]
    if not parts or not all(p.isdigit() and 1 <= int(p) <= n for p in parts):
        return None
    seen: list[int] = []
    for p in parts:
        if int(p) - 1 not in seen:
            seen.append(int(p) - 1)
    return seen


class RelevanceLabeler:
    def __init__(self, io: IO, todo: list[dict[str, str]], snapshot: dict[int, dict[str, Any]], out_csv: Path,
                 keywords: list[str], kw_help: dict[str, str], tags: list[tuple[str, str]], version: str,
                 split: str, opener: Callable[[str], Any], clock: Callable[[], float] = time.monotonic):
        self.io, self.todo, self.snap, self.out_csv = io, todo, snapshot, out_csv
        self.keywords, self.kw_help, self.tags, self.version, self.split = keywords, kw_help, tags, version, split
        self.opener, self.clock = opener, clock
        self.history: list[str] = []
        self.session = {"k": 0, "d": 0}

    # ---------- 화면 ----------
    def show_help(self) -> None:
        io = self.io
        io.say(f"기준 요약({CRITERIA.name}): 글의 주제가 키워드 정의에 해당하면 k, 아니면 d. 애매하면 판정하고 이유 끝에 ?")
        io.say("키워드:")
        for i, k in enumerate(self.keywords, 1):
            io.say(f"{i:>2}. {k} — {self.kw_help.get(k, '')}", "  ")
        io.say("drop tag:")
        for i, (t, d) in enumerate(self.tags, 1):
            io.say(f"{i:>2}. {t} — {d}", "  ")
        io.say("명령: k keep · d drop · u 되돌리기 · s 나중에 · o URL 열기 · h 기준 · q 저장하고 종료")

    def show_item(self, rec: dict[str, Any], n: int, total: int) -> None:
        io = self.io
        io.say("─" * min(io.width, 80))
        io.say(f"[{n}/{total}] {rec['title']}")
        io.say(f"소스 {rec['source']} · 날짜 {_date(rec.get('published_at') or '')} · 언어 {rec['lang']}")
        body = (rec.get("text_head") or "").strip() or (rec.get("summary_feed") or "").strip()
        label = "본문" if (rec.get("text_head") or "").strip() else "피드 요약"
        if rec.get("channel") == "video":
            label = "설명"
        io.say(f"{label}: {re.sub(r'\s+', ' ', body[:BODY_CHARS]) or '(없음)'}")
        io.say(f"URL {rec['url']}")

    # ---------- 입력 ----------
    def ask_keywords(self) -> list[str] | None:
        io = self.io
        for i, k in enumerate(self.keywords, 1):
            io.say(f"{i:>2}. {k}", "  ")
        while True:
            ans = io.ask("키워드 번호(여러 개면 공백, 첫째가 주된 것, 빈 줄은 취소) > ")
            if not ans:
                return None
            picked = _pick(ans, len(self.keywords))
            if picked is not None:
                return [self.keywords[i] for i in picked]
            io.say(f"1~{len(self.keywords)} 사이 번호로")

    def ask_tags(self) -> list[str]:
        io = self.io
        for i, (t, _) in enumerate(self.tags, 1):
            io.say(f"{i:>2}. {t}", "  ")
        while True:
            ans = io.ask("tag 번호(여러 개면 공백, 빈 줄은 건너뛰기) > ")
            if not ans:
                return []
            picked = _pick(ans, len(self.tags))
            if picked is not None:
                return [self.tags[i][0] for i in picked]
            io.say(f"1~{len(self.tags)} 사이 번호로")

    def ask_why(self) -> str:
        while True:
            why = self.io.ask("이유 한 줄(애매하면 끝에 ?) > ")
            if why:
                return why
            self.io.say("이유는 필수")

    # ---------- 진행 ----------
    def done_ids(self) -> set[str]:
        return {r["item_id"] for r in read_labels(self.out_csv) if _is_done_row(r, self.split)}

    def unsure_line(self) -> None:
        rows = [r for r in read_labels(self.out_csv) if _is_done_row(r, self.split)]
        if not rows:
            return
        q = sum(r["why"].rstrip().endswith("?") for r in rows)
        ratio = q / len(rows)
        msg = f"지금까지 {len(rows)}건 중 ? {q}건({ratio:.0%})"
        if ratio > UNSURE_LIMIT:
            msg += " — 20%를 넘음: 기준 문서를 고칠 때(멈추고 ? 글을 모아 기준 보강)"
        self.io.say(msg)

    def row(self, item: dict[str, str], rec: dict[str, Any], label: str, kws: list[str], why: str,
            tags: list[str]) -> dict[str, Any]:
        score = rec.get("score_v0")
        return {"item_id": item["item_id"], "source": rec["source"], "lang": rec["lang"], "title": rec["title"],
                "url": rec["url"], "score_v0": "" if score is None else score,
                "decision_v0": rec.get("decision_v0", ""), "reason_v0": rec.get("reason_v0", ""), "label": label,
                "keyword_ids": ";".join(kws), "why": why, "tag": ";".join(tags), "reason_grounded": "",
                "criteria_version": self.version, "labeled_at": datetime.now(KST).isoformat(timespec="seconds"),
                "split": self.split, "relabel_of": "", "stratum": item.get("stratum", "")}

    def run(self) -> int:
        io = self.io
        t0 = self.clock()
        total = len(self.todo)
        done = self.done_ids()
        queue = [t for t in self.todo if t["item_id"] not in done]
        by_id = {t["item_id"]: t for t in self.todo}
        missing = [t["item_id"] for t in queue if int(t["item_id"]) not in self.snap]
        if missing:
            io.say(f"스냅숏에 없는 글 {len(missing)}건: {', '.join(missing[:10])}")
            return 1
        if not queue:
            io.say(f"모두 라벨함({total}건): {self.out_csv}")
            self.finish(t0)
            return 0
        io.say(f"라벨 {len(done & set(by_id))}/{total}건 끝남, 남은 {len(queue)}건 → {self.out_csv}")
        io.say("h 기준 요약 · q 저장하고 종료")
        try:
            while queue:
                item = queue[0]
                rec = self.snap[int(item["item_id"])]
                n_done = len(self.done_ids() & set(by_id))
                self.show_item(rec, n_done + 1, total)
                while True:
                    cmd = io.ask("[k/d/s/u/o/h/q] > ").lower()
                    if cmd in ("k", "d"):
                        if cmd == "k":
                            kws = self.ask_keywords()
                            if kws is None:
                                continue
                            tags: list[str] = []
                        else:
                            kws, tags = [], self.ask_tags()
                        why = self.ask_why()
                        append_label(self.out_csv, self.row(item, rec, cmd, kws, why, tags))
                        self.history.append(item["item_id"])
                        self.session[cmd] += 1
                        queue.pop(0)
                        if (n_done + 1) % EVERY == 0:
                            self.unsure_line()
                        break
                    if cmd == "s":
                        queue.append(queue.pop(0))
                        io.say("나중에")
                        break
                    if cmd == "u":
                        if not self.history:
                            io.say("되돌릴 것 없음(이번 실행에서 쓴 라벨만)")
                            continue
                        last = self.history.pop()
                        lab = [r for r in read_labels(self.out_csv) if r["item_id"] == last and _is_done_row(r, self.split)]
                        remove_last(self.out_csv, last, self.split)
                        if lab:
                            self.session[lab[-1]["label"]] = max(0, self.session.get(lab[-1]["label"], 0) - 1)
                        queue.insert(0, by_id[last])
                        io.say(f"되돌림: {self.snap[int(last)]['title']}")
                        break
                    if cmd == "o":
                        self.opener(rec["url"])
                        continue
                    if cmd == "h":
                        self.show_help()
                        continue
                    if cmd == "q":
                        raise Quit
                    io.say("k keep · d drop · s 나중에 · u 되돌리기 · o URL 열기 · h 기준 · q 종료")
        except Quit:
            pass
        self.finish(t0)
        return 0

    def finish(self, t0: float) -> None:
        rows = [r for r in read_labels(self.out_csv) if _is_done_row(r, self.split)]
        keep = sum(r["label"] == "k" for r in rows)
        mins = (self.clock() - t0) / 60
        self.io.say(f"이번 실행: keep {self.session['k']} · drop {self.session['d']} · {mins:.1f}분"
                    f" | 파일 전체({self.split}): keep {keep} · drop {len(rows) - keep} → {self.out_csv}")


def main(argv: list[str] | None = None, inp: TextIO | None = None, out: TextIO | None = None,
         opener: Callable[[str], Any] = webbrowser.open, width: int | None = None,
         clock: Callable[[], float] = time.monotonic) -> int:
    ap = argparse.ArgumentParser(description="사람 라벨 CLI")
    sub = ap.add_subparsers(dest="task", required=True)
    rel = sub.add_parser("relevance", help="관련성 keep/drop 라벨")
    rel.add_argument("--todo", type=Path, default=LABELS_DIR / "relevance_v1_dev.todo.csv")
    rel.add_argument("--snapshot", type=Path, default=None, help="없으면 todo 이름의 스냅숏")
    rel.add_argument("--out", type=Path, default=LABELS_DIR / "relevance_v1.csv")
    rel.add_argument("--split", default="dev")
    rel.add_argument("--criteria", type=Path, default=CRITERIA)
    rel.add_argument("--keywords", type=Path, default=KEYWORDS)
    a = ap.parse_args(argv)

    io = IO(inp, out, width)
    snap_path = a.snapshot or SNAPSHOTS_DIR / a.todo.name.removesuffix(".todo.csv") / "items.jsonl"
    for p in (a.todo, snap_path):
        if not p.exists():
            io.say(f"없음: {p} (먼저 uv run python -m eval.relevance_sample)")
            return 1
    with a.todo.open(encoding="utf-8", newline="") as f:
        todo = sorted(csv.DictReader(f), key=lambda r: int(r.get("order") or 0))
    lab = RelevanceLabeler(io, todo, load_snapshot(snap_path), a.out, keyword_ids(a.keywords),
                           keyword_help(a.criteria), drop_tags(a.criteria), criteria_version(a.criteria),
                           a.split, opener, clock)
    return lab.run()


if __name__ == "__main__":
    sys.exit(main())
