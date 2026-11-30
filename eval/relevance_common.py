"""관련성 평가셋 도구 공통: 경로, 라벨 열, 스냅숏 읽기, 기준 문서·키워드 읽기(실행 시점), 화면 폭 줄바꿈.

키워드 id는 `config/keywords.yaml`, drop tag와 경계 사례 id는 `eval/criteria/relevance_v1.md`에서 읽는다(코드에 박지 않음).
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))
CRITERIA = ROOT / "eval" / "criteria" / "relevance_v1.md"
KEYWORDS = ROOT / "config" / "keywords.yaml"
LABELS_DIR = ROOT / "eval" / "labels"
SNAPSHOTS_DIR = ROOT / "eval" / "snapshots"

# 113 3장 열 + stratum + review_kind(120 3.4: adjudicate/audit/빈칸=처음부터 사람 라벨).
# labeler는 사람 라벨이면 쓰지 않는다(심판 LLM 라벨만 끝에 붙임)
LABEL_COLUMNS = ["item_id", "source", "lang", "title", "url", "score_v0", "decision_v0", "reason_v0", "label",
                 "keyword_ids", "why", "tag", "reason_grounded", "criteria_version", "labeled_at", "split",
                 "relabel_of", "stratum", "review_kind"]
TODO_COLUMNS = ["order", "item_id", "source", "lang", "title", "url", "stratum"]


def snapshot_path(name: str) -> Path:
    return SNAPSHOTS_DIR / name / "items.jsonl"


def load_snapshot(path: Path) -> dict[int, dict[str, Any]]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            out[int(rec["id"])] = rec
    return out


def criteria_version(path: Path = CRITERIA) -> str:
    m = re.search(r"_(v\d+(?:\.\d+)?)$", path.stem)
    return m.group(1) if m else path.stem


def keyword_ids(path: Path = KEYWORDS) -> list[str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [k["id"] for k in data["keywords"]]


def _section(text: str, pattern: str) -> str:
    """'## ' 제목이 pattern에 맞는 절의 본문(다음 '## '까지). 없으면 빈 문자열."""
    parts = re.split(r"^(## .*)$", text, flags=re.M)
    for i in range(1, len(parts), 2):
        if re.search(pattern, parts[i]):
            return parts[i + 1]
    return ""


def _rows(section: str) -> list[list[str]]:
    rows = []
    for line in section.splitlines():
        if line.startswith("|") and not re.match(r"^\|[\s\-:|]+\|$", line):
            rows.append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))])
    return rows[1:] if rows else []  # 머리 줄 제외


def _tick(cell: str) -> str:
    return cell.strip().strip("`").strip()


def drop_tags(path: Path = CRITERIA) -> list[tuple[str, str]]:
    """(tag, 정의). 기준 문서 'drop 유형 tag' 절의 표."""
    sec = _section(path.read_text(encoding="utf-8"), r"tag")
    return [(_tick(r[0]), r[1] if len(r) > 1 else "") for r in _rows(sec) if _tick(r[0])]


def keyword_help(path: Path = CRITERIA) -> dict[str, str]:
    """keyword_id → '해당하는 글' 설명. 기준 문서 '키워드 표' 절."""
    sec = _section(path.read_text(encoding="utf-8"), r"키워드 표")
    return {_tick(r[0]): (r[2] if len(r) > 2 else r[-1]) for r in _rows(sec) if len(r) >= 2}


def boundary_ids(path: Path = CRITERIA, sources: set[str] | None = None) -> set[int]:
    """경계 사례 표의 글 id(첫 열) + 표 안에서 '<소스> <id>'로 언급된 글 id."""
    sec = _section(path.read_text(encoding="utf-8"), r"경계 사례")
    ids: set[int] = set()
    for r in _rows(sec):
        if r and r[0].isdigit():
            ids.add(int(r[0]))
        if sources:
            for src, num in re.findall(r"(?<![A-Za-z0-9_])([a-z][a-z0-9_]*) (\d+)(?!\d)", " ".join(r)):
                if src in sources:
                    ids.add(int(num))
    return ids


def is_korean(text: str) -> bool:
    return bool(re.search(r"[가-힣]", text or ""))


# ---------- 화면 폭(동아시아 글자 폭 2) ----------
def cell_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def wrap(text: str, width: int, indent: str = "") -> list[str]:
    """글자 폭 기준 줄바꿈. 줄바꿈 문자는 유지, 가능하면 공백에서 끊는다."""
    width = max(10, width - len(indent))
    out: list[str] = []
    for para in (text or "").split("\n"):
        line, w, last_space = "", 0, -1
        for ch in para:
            cw = cell_width(ch)
            if w + cw > width:
                if last_space > 0:
                    out.append(line[:last_space].rstrip())
                    line = line[last_space + 1:]
                else:
                    out.append(line)
                    line = ""
                w = sum(cell_width(c) for c in line)
                last_space = -1
            line += ch
            w += cw
            if ch == " ":
                last_space = len(line) - 1
        out.append(line)
    return [indent + x for x in out]
