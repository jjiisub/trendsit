"""사람 라벨·확인 웹 화면(아이폰 Safari 우선). 기획 120 3.3·3.4.

    uv run python -m eval.label_web [--port 8789] [--data eval] [--labels …] [--pair-labels …]

묶음 = 모드(relevance 관련성 / same_event 묶기) × split(dev/test) × 종류
  adjudicate 갈린 것 확인: 세 모델 답을 보여 주고 하나를 골라 그대로 쓰거나 고친다
  audit      가린 채 확인: 모델 답을 화면에도 API 응답에도 넣지 않는다
  direct     처음부터 직접 라벨(관련성 dev만, 기존 화면)

- 127.0.0.1에만 바인딩한다(앞단 Cloudflare Access가 인증. 앱 자체 인증 없음)
- 데이터 폴더(`labels/`·`snapshots/`를 담은 곳)는 --data 또는 환경 변수 LABEL_WEB_DATA, 기본 eval/.
  합의·todo·스냅숏은 요청 때마다 있는지 보고 바뀌었으면 다시 읽는다(서버 재시작 없이 새 파일이 보인다)
- GET  /                화면 하나(eval/label_web.html, 인라인 CSS·JS)
- GET  /api/home        묶음 목록과 남은 수. 파일이 없으면 ready=false("준비 중")
- GET  /api/state?b=…   묶음 하나. 표시용 필드만(점수·필터 결정·카드 relevance·유사도·판정기 답·층은 없음).
                        모델 답(models)은 adjudicate 묶음에서만 넣는다. b가 없으면 관련성 dev 직접 라벨
- POST /api/label       {bundle, item_id|pair_id, label, …} 저장·수정(같은 split의 사람 줄을 바꾼다)
- POST /api/label/delete {bundle, item_id|pair_id} 또는 DELETE /api/label?b=…&item_id=…  라벨 지우기
- 기록: 관련성은 CLI(eval/label.py)와 같은 relevance_v1.csv(끝 열 review_kind), 묶기는 same_event_v1.csv.
  임시 파일에 다 쓴 뒤 교체한다
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import threading
from collections.abc import Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import label as cli
from .relevance_common import (
    CRITERIA,
    KEYWORDS,
    KST,
    LABEL_COLUMNS,
    ROOT,
    _rows,
    _section,
    criteria_version,
    drop_tags,
    keyword_help,
    keyword_ids,
    load_snapshot,
)

HTML = Path(__file__).with_name("label_web.html")
HOST = "127.0.0.1"
BAD_BODY = "본문이상"  # k에도 붙일 수 있는 유일한 tag(기준 문서 4장)
PAIR_CRITERIA = ROOT / "eval" / "criteria" / "same_event_v1.md"
PAIR_COLUMNS = ["pair_id", "week", "a", "b", "label", "why", "tags", "labeler", "criteria", "labeled_at", "split",
                "review_kind"]
DEFAULT_DATA = ROOT / "eval"
DIRECT = "relevance-dev-direct"
BUNDLES = [(m, s, k) for m in ("relevance", "same_event") for s in ("dev", "test") for k in ("adjudicate", "audit")]
BUNDLES.append(("relevance", "dev", "direct"))
MODE_NAME = {"relevance": "관련성", "same_event": "묶기"}
KIND_NAME = {"adjudicate": "갈린 것 확인", "audit": "가린 채 확인", "direct": "처음부터 직접 라벨"}


class Invalid(ValueError):
    pass


def now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def one_line(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def rewrite(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    """임시 파일에 다 쓰고 fsync 뒤 교체(중간에 끊겨도 원래 파일이 남는다)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_csv(path: Path, default: list[str]) -> tuple[list[str], list[dict[str, str]]]:
    if not path.exists():
        return list(default), []
    with path.open(encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or default), list(r)


def split_list(s: str | None) -> list[str]:
    return [x.strip() for x in (s or "").split(";") if x.strip()]


def why_and_unsure(body: dict[str, Any], required: bool) -> str:
    """이유 한 줄. 애매하면 끝에 ' ?'. required=False(가린 채 확인)면 빈칸 허용."""
    why = one_line(body.get("why"))
    unsure = bool(body.get("unsure")) or why.endswith("?")
    why = why.rstrip("? ").strip()
    if not why and required:
        raise Invalid("이유 한 줄 필수")
    if unsure:
        why = f"{why} ?".strip()
    return why


class Files:
    """경로별 캐시. 파일이 바뀌면(mtime·크기) 다시 읽고, 없으면 None."""

    def __init__(self) -> None:
        self._c: dict[Path, tuple[tuple[int, int], Any]] = {}
        self._lock = threading.Lock()

    def get(self, path: Path, loader: Callable[[Path], Any]) -> Any:
        try:
            st = path.stat()
        except FileNotFoundError:
            return None
        key = (st.st_mtime_ns, st.st_size)
        with self._lock:
            hit = self._c.get(path)
            if hit and hit[0] == key:
                return hit[1]
        val = loader(path)
        with self._lock:
            self._c[path] = (key, val)
        return val


def _load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _load_pairs(path: Path) -> dict[str, dict[str, Any]]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            out[str(rec["pair_id"])] = rec
    return out


def _load_items(path: Path) -> dict[str, dict[str, Any]]:
    return {str(k): v for k, v in load_snapshot(path).items()}


def model_answers(row: dict[str, str]) -> list[dict[str, Any]]:
    """합의 CSV 한 줄 → 모델별 답(label·kw·tag·why). 모델 이름은 label_<slug> 열에서 읽는다."""
    out = []
    for col in row:
        if col and col.startswith("label_"):
            slug = col.removeprefix("label_")
            out.append({"model": slug, "label": (row.get(col) or "").strip(),
                        "keyword_ids": split_list(row.get(f"kw_{slug}")), "tag": split_list(row.get(f"tag_{slug}")),
                        "why": one_line(row.get(f"why_{slug}"))})
    return out


# ---------------------------------------------------------------- 모드
class Relevance:
    name = "relevance"
    id_field = "item_id"
    snap_name = "items.jsonl"
    columns = LABEL_COLUMNS

    def __init__(self, labels_path: Path, criteria: Path, keywords: Path):
        self.labels_path, self.criteria_path = labels_path, criteria
        self.keywords = keyword_ids(keywords)
        self.kw_help = keyword_help(criteria)
        sec = _rows(_section(criteria.read_text(encoding="utf-8"), r"키워드 표"))
        self.kw_def = {r[0].strip("`").strip(): r[1] for r in sec if len(r) >= 2}  # 정의(filter.yaml) 열
        self.tags = drop_tags(criteria)
        self.version = criteria_version(criteria)
        self.lock = threading.Lock()

    def view(self, rec: dict[str, Any], order: int) -> dict[str, Any]:
        """화면에 보일 필드만 고른다(화이트리스트). 숨길 필드는 여기서 빠진다."""
        head = (rec.get("text_head") or "").strip()
        body = head or (rec.get("summary_feed") or "").strip()
        kind = "설명" if rec.get("channel") == "video" else ("본문" if head else "피드 요약")
        return {"id": str(rec["id"]), "order": order, "title": rec["title"], "source": rec["source"],
                "date": cli._date(rec.get("published_at") or ""), "lang": rec["lang"],
                "body": re.sub(r"\s+", " ", body[:cli.BODY_CHARS]).strip(), "body_kind": kind, "url": rec["url"]}

    def is_done(self, r: dict[str, str], split: str) -> bool:
        return cli._is_done_row(r, split)

    def label_out(self, r: dict[str, str]) -> dict[str, Any]:
        return {"label": r["label"], "keyword_ids": split_list(r.get("keyword_ids")), "tag": split_list(r.get("tag")),
                "why": r.get("why") or "", "labeled_at": r.get("labeled_at") or ""}

    def form_state(self) -> dict[str, Any]:
        text = self.criteria_path.read_text(encoding="utf-8")
        return {"keywords": [{"id": k, "help": self.kw_help.get(k, ""), "def": self.kw_def.get(k, "")}
                             for k in self.keywords],
                "tags": [{"tag": t, "def": d} for t, d in self.tags], "bad_body_tag": BAD_BODY,
                "criteria": {"name": self.criteria_path.name, "version": self.version, "text": text,
                             "summary": relevance_summary(text)}}

    def validate(self, body: dict[str, Any], why_required: bool) -> dict[str, Any]:
        lab = body.get("label")
        if lab not in ("k", "d"):
            raise Invalid("label은 k 또는 d")
        kws = body.get("keyword_ids") or []
        tags = body.get("tag") or []
        if not isinstance(kws, list) or not isinstance(tags, list):
            raise Invalid("keyword_ids·tag는 목록")
        kws = list(dict.fromkeys(str(x) for x in kws))
        tags = list(dict.fromkeys(str(x) for x in tags))
        tag_names = {t for t, _ in self.tags}
        if body.get("bad_body") and BAD_BODY in tag_names and BAD_BODY not in tags:
            tags = [BAD_BODY] + tags
        if lab == "k":
            if not kws:
                raise Invalid("포함이면 키워드 1개 이상")
            if bad := [k for k in kws if k not in self.keywords]:
                raise Invalid(f"없는 키워드: {', '.join(bad)}")
            if [t for t in tags if t != BAD_BODY]:
                raise Invalid(f"포함에는 tag {BAD_BODY}만")
        else:
            if kws:
                raise Invalid("제외에는 키워드를 붙이지 않음")
            if bad := [t for t in tags if t not in tag_names]:
                raise Invalid(f"없는 tag: {', '.join(bad)}")
            if not [t for t in tags if t != BAD_BODY]:
                raise Invalid("제외면 제외 유형 1개 필수")
        return {"label": lab, "keyword_ids": ";".join(kws), "tag": ";".join(tags),
                "why": why_and_unsure(body, why_required)}

    def row(self, rec: dict[str, Any], todo: dict[str, str] | None, split: str, v: dict[str, Any]) -> dict[str, Any]:
        score = rec.get("score_v0")
        return {"item_id": str(rec["id"]), "source": rec["source"], "lang": rec["lang"], "title": rec["title"],
                "url": rec["url"], "score_v0": "" if score is None else score,
                "decision_v0": rec.get("decision_v0", ""), "reason_v0": rec.get("reason_v0", ""),
                "label": v["label"], "keyword_ids": v["keyword_ids"], "why": v["why"], "tag": v["tag"],
                "reason_grounded": "", "criteria_version": self.version, "labeled_at": now(), "split": split,
                "relabel_of": "", "stratum": (todo or {}).get("stratum", "")}


class SameEvent:
    name = "same_event"
    id_field = "pair_id"
    snap_name = "pairs.jsonl"
    columns = PAIR_COLUMNS

    def __init__(self, labels_path: Path, criteria: Path):
        self.labels_path, self.criteria_path = labels_path, criteria
        text = criteria.read_text(encoding="utf-8")
        self.tags = [(r[0].strip().strip("`").strip(), r[1] if len(r) > 1 else "")
                     for r in _rows(_section(text, r"^## 3\.")) if r and r[0].strip("` ")]
        self.version = criteria_version(criteria)
        self.lock = threading.Lock()

    @staticmethod
    def side(x: dict[str, Any]) -> dict[str, Any]:
        return {"id": str(x.get("id", "")), "title": x.get("title") or "", "source": x.get("source") or "",
                "date": cli._date(x.get("published_at") or ""), "lang": x.get("lang") or "",
                "body": re.sub(r"\s+", " ", (x.get("body") or "")[:cli.BODY_CHARS]).strip(), "url": x.get("url") or ""}

    def view(self, rec: dict[str, Any], order: int) -> dict[str, Any]:
        """글 쌍 화이트리스트. sim·cluster_same_v0·decide_v0는 빠진다."""
        return {"id": str(rec["pair_id"]), "order": order, "week": rec.get("week") or "",
                "a": self.side(rec.get("a") or {}), "b": self.side(rec.get("b") or {})}

    def is_done(self, r: dict[str, str], split: str) -> bool:
        return r.get("split") == split and (r.get("labeler") or "user") == "user" and r.get("label") in ("s", "d")

    def label_out(self, r: dict[str, str]) -> dict[str, Any]:
        return {"label": r["label"], "tags": split_list(r.get("tags")), "why": r.get("why") or "",
                "labeled_at": r.get("labeled_at") or ""}

    def form_state(self) -> dict[str, Any]:
        text = self.criteria_path.read_text(encoding="utf-8")
        return {"tags": [{"tag": t, "def": d} for t, d in self.tags],
                "criteria": {"name": self.criteria_path.name, "version": self.version, "text": text,
                             "summary": pair_summary(text)}}

    def validate(self, body: dict[str, Any], why_required: bool) -> dict[str, Any]:
        lab = body.get("label")
        if lab not in ("s", "d"):
            raise Invalid("label은 s 또는 d")
        tags = body.get("tags") or []
        if not isinstance(tags, list):
            raise Invalid("tags는 목록")
        tags = list(dict.fromkeys(str(x) for x in tags))
        names = {t for t, _ in self.tags}
        if bad := [t for t in tags if t not in names]:
            raise Invalid(f"없는 tag: {', '.join(bad)}")
        return {"label": lab, "tags": ";".join(tags), "why": why_and_unsure(body, why_required)}

    def row(self, rec: dict[str, Any], todo: dict[str, str] | None, split: str, v: dict[str, Any]) -> dict[str, Any]:
        return {"pair_id": str(rec["pair_id"]), "week": rec.get("week") or "", "a": (rec.get("a") or {}).get("id", ""),
                "b": (rec.get("b") or {}).get("id", ""), "label": v["label"], "why": v["why"], "tags": v["tags"],
                "labeler": "user", "criteria": self.version, "labeled_at": now(), "split": split}


def relevance_summary(text: str) -> list[dict[str, Any]]:
    """기준 문서 한 화면 요약: 1장 첫 문장, 3장 번호 목록, 2.1절 목록."""
    defin = _section(text, r"^## 1\.").strip()
    first = re.split(r"(?<=다\.)\s", defin, maxsplit=1)[0] if defin else ""
    steps = re.findall(r"^\d+\.\s+(.*)$", _section(text, r"^## 3\."), flags=re.M)
    m = re.search(r"^### 2\.1.*?$(.*?)(?=^#{2,3} |\Z)", text, flags=re.M | re.S)
    interp = re.findall(r"^- (.*)$", m.group(1), flags=re.M) if m else []
    return [{"title": "한 줄 정의", "kind": "p", "items": [first]},
            {"title": "판정 순서", "kind": "ol", "items": steps},
            {"title": "확정 해석(2.1)", "kind": "ul", "items": interp}]


def pair_summary(text: str) -> list[dict[str, Any]]:
    """묶기 기준 요약: 1장 첫 문단, 2장 번호 목록."""
    defin = _section(text, r"^## 1\.").strip()
    first = defin.split("\n\n", 1)[0].strip() if defin else ""
    steps = re.findall(r"^\d+\.\s+(.*)$", _section(text, r"^## 2\."), flags=re.M)
    return [{"title": "정의", "kind": "p", "items": [first]}, {"title": "판정 순서", "kind": "ol", "items": steps}]


# ---------------------------------------------------------------- 앱
class App:
    def __init__(self, data: Path = DEFAULT_DATA, labels: Path | None = None, pair_labels: Path | None = None,
                 criteria: Path = CRITERIA, pair_criteria: Path = PAIR_CRITERIA, keywords: Path = KEYWORDS):
        self.labels_dir, self.snap_dir = data / "labels", data / "snapshots"
        self.modes = {"relevance": Relevance(labels or self.labels_dir / "relevance_v1.csv", criteria, keywords),
                      "same_event": SameEvent(pair_labels or self.labels_dir / "same_event_v1.csv", pair_criteria)}
        self.files = Files()

    # ---------- 묶음 ----------
    @staticmethod
    def parse(key: str | None) -> tuple[str, str, str]:
        key = key or DIRECT
        for m, s, k in BUNDLES:
            if key == f"{m}-{s}-{k}":
                return m, s, k
        raise Invalid("없는 묶음")

    def bundle(self, key: str | None) -> dict[str, Any]:
        """묶음의 글 목록(스냅숏 레코드·todo 줄·모델 답). 파일이 없으면 ready=False."""
        m, s, k = self.parse(key)
        mode = self.modes[m]
        base = f"{m}_v1_{s}"
        todo_p, cons_p = self.labels_dir / f"{base}.todo.csv", self.labels_dir / f"{base}.consensus.csv"
        snap_p = self.snap_dir / base / mode.snap_name
        out: dict[str, Any] = {"key": f"{m}-{s}-{k}", "mode": m, "split": s, "kind": k, "ready": False, "note": "",
                               "entries": []}
        need = [todo_p, snap_p] if k == "direct" else [cons_p, snap_p]
        if missing := [p.name for p in need if not p.exists()]:
            out["note"] = "파일 없음: " + ", ".join(missing)
            return out
        try:
            snap = self.files.get(snap_p, _load_items if m == "relevance" else _load_pairs)
            todo = self.files.get(todo_p, _load_rows) or []
            cons = [] if k == "direct" else self.files.get(cons_p, _load_rows)
        except (OSError, ValueError, KeyError) as e:  # 쓰는 중인 파일 등
            out["note"] = f"읽기 실패: {type(e).__name__}"
            return out
        if snap is None or (k != "direct" and cons is None):
            out["note"] = "파일 없음"
            return out
        tid = mode.id_field
        todo_by = {str(t.get(tid, "")): t for t in todo}
        order = {i: int(t.get("order") or n) for n, (i, t) in enumerate(todo_by.items(), 1)}
        if k == "direct":
            rows = [(i, None) for i in sorted(todo_by, key=lambda i: order[i])]
        else:
            picked = [r for r in cons if (r.get("review_kind") or "").strip() == k]
            picked.sort(key=lambda r: order.get(str(r.get("id")), 10**9))  # todo 순서(B가 섞어 둔 것)
            rows = [(str(r.get("id")), r) for r in picked]
        lost = 0
        for n, (i, crow) in enumerate(rows, 1):
            rec = snap.get(i)
            if rec is None:
                lost += 1
                continue
            out["entries"].append({"id": i, "order": n, "rec": rec, "todo": todo_by.get(i), "cons": crow})
        out["ready"] = True
        if lost:
            out["note"] = f"스냅숏에 없는 {lost}건 뺌"
        return out

    def done_map(self, m: str, split: str) -> dict[str, dict[str, str]]:
        mode = self.modes[m]
        out = {}
        for r in read_csv(mode.labels_path, mode.columns)[1]:
            if mode.is_done(r, split):
                out.setdefault(str(r.get(mode.id_field, "")), r)
        return out

    def home(self) -> dict[str, Any]:
        out = []
        done_cache: dict[tuple[str, str], dict[str, Any]] = {}
        for m, s, k in BUNDLES:
            b = self.bundle(f"{m}-{s}-{k}")
            if (m, s) not in done_cache:
                done_cache[(m, s)] = self.done_map(m, s)
            done = done_cache[(m, s)]
            ids = [e["id"] for e in b["entries"]]
            out.append({"key": b["key"], "mode": m, "split": s, "kind": k, "ready": b["ready"], "note": b["note"],
                        "title": f"{MODE_NAME[m]} · {s} · {KIND_NAME[k]}", "total": len(ids),
                        "done": sum(i in done for i in ids)})
        return {"bundles": out}

    def state(self, key: str | None) -> dict[str, Any]:
        b = self.bundle(key)
        m, s, k = b["mode"], b["split"], b["kind"]
        mode = self.modes[m]
        st: dict[str, Any] = {"bundle": b["key"], "mode": m, "split": s, "kind": k, "ready": b["ready"],
                              "note": b["note"], "title": f"{MODE_NAME[m]} · {s} · {KIND_NAME[k]}",
                              "labels_file": mode.labels_path.name, "unsure_limit": cli.UNSURE_LIMIT,
                              "why_required": k != "audit"}
        st |= mode.form_state()
        st["items"] = [mode.view(e["rec"], e["order"]) for e in b["entries"]]
        done = self.done_map(m, s)
        st["labels"] = {e["id"]: mode.label_out(done[e["id"]]) for e in b["entries"] if e["id"] in done}
        if k == "adjudicate":  # 모델 답은 갈린 것 확인에서만
            st["models"] = {e["id"]: model_answers(e["cons"]) for e in b["entries"]}
        return st

    # ---------- 쓰기 ----------
    def _target(self, body: dict[str, Any]) -> tuple[dict[str, Any], Relevance | SameEvent, dict[str, Any]]:
        b = self.bundle(body.get("bundle"))
        if not b["ready"]:
            raise Invalid("준비 중인 묶음")
        mode = self.modes[b["mode"]]
        i = str(body.get(mode.id_field, "")).strip()
        e = next((x for x in b["entries"] if x["id"] == i), None)
        if e is None:
            raise Invalid("목록에 없는 글" if mode.name == "relevance" else "목록에 없는 쌍")
        return b, mode, e

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        b, mode, e = self._target(body)
        v = mode.validate(body, why_required=b["kind"] != "audit")
        new = mode.row(e["rec"], e["todo"], b["split"], v)
        kind = "" if b["kind"] == "direct" else b["kind"]
        with mode.lock:
            fields, rows = read_csv(mode.labels_path, mode.columns)
            for c in mode.columns:
                if c not in fields:
                    fields.append(c)  # 기존 파일에 review_kind 열이 없으면 끝에 붙인다(기존 줄은 빈칸)
            idx = [n for n, r in enumerate(rows) if str(r.get(mode.id_field)) == e["id"] and mode.is_done(r, b["split"])]
            # 모델 답을 한 번 본 라벨(adjudicate)은 다른 묶음에서 고쳐도 adjudicate로 남긴다
            if idx and (rows[idx[0]].get("review_kind") or "") == "adjudicate":
                kind = "adjudicate"
            new["review_kind"] = kind
            if idx:
                rows[idx[0]] = new
                rows = [r for n, r in enumerate(rows) if n not in idx[1:]]
            else:
                rows.append(new)
            rewrite(mode.labels_path, fields, rows)
        return {"ok": True, "id": e["id"], "replaced": bool(idx), "label": mode.label_out(new)}

    def delete(self, body: dict[str, Any]) -> dict[str, Any]:
        b, mode, e = self._target(body)
        with mode.lock:
            fields, rows = read_csv(mode.labels_path, mode.columns)
            keep = [r for r in rows if not (str(r.get(mode.id_field)) == e["id"] and mode.is_done(r, b["split"]))]
            if len(keep) != len(rows):
                rewrite(mode.labels_path, fields, keep)
        return {"ok": True, "id": e["id"], "deleted": len(rows) - len(keep)}


class Handler(BaseHTTPRequestHandler):
    app: App  # make_server가 채운다
    server_version = "label-web"

    def log_message(self, fmt: str, *args: Any) -> None:  # 요청 로그는 stderr에 짧게
        sys.stderr.write(f"{self.command} {self.path} {args[1] if len(args) > 1 else ''}\n")

    def send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def json(self, status: int, obj: Any) -> None:
        self.send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def read_json(self) -> dict[str, Any]:
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise Invalid("Content-Type은 application/json")
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError as e:
            raise Invalid("JSON이 아님") from e
        if not isinstance(body, dict):
            raise Invalid("JSON 객체가 아님")
        return body

    def handle_api(self, fn: Callable[[], Any]) -> None:
        try:
            self.json(200, fn())
        except Invalid as e:
            self.json(400, {"ok": False, "error": str(e)})

    def do_GET(self) -> None:
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/":
            self.send(200, HTML.read_bytes(), "text/html; charset=utf-8")
        elif u.path == "/api/home":
            self.handle_api(self.app.home)
        elif u.path == "/api/state":
            self.handle_api(lambda: self.app.state((q.get("b") or [None])[0]))
        else:
            self.json(404, {"ok": False, "error": "없음"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/label":
            self.handle_api(lambda: self.app.save(self.read_json()))
        elif path == "/api/label/delete":
            self.handle_api(lambda: self.app.delete(self.read_json()))
        else:
            self.json(404, {"ok": False, "error": "없음"})

    def do_DELETE(self) -> None:
        u = urlparse(self.path)
        if u.path == "/api/label":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            self.handle_api(lambda: self.app.delete(q | {"bundle": q.get("b")}))
        else:
            self.json(404, {"ok": False, "error": "없음"})


def make_server(app: App, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    return ThreadingHTTPServer((HOST, port), handler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="사람 라벨·확인 웹 화면(관련성·묶기)")
    ap.add_argument("--port", type=int, default=8789)
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("LABEL_WEB_DATA") or DEFAULT_DATA),
                    help="labels/·snapshots/를 담은 폴더(기본 eval/, 환경 변수 LABEL_WEB_DATA)")
    ap.add_argument("--labels", type=Path, default=None, help="관련성 사람 라벨 CSV(기본 <data>/labels/relevance_v1.csv)")
    ap.add_argument("--pair-labels", type=Path, default=None, help="묶기 사람 라벨 CSV(기본 <data>/labels/same_event_v1.csv)")
    ap.add_argument("--criteria", type=Path, default=CRITERIA)
    ap.add_argument("--pair-criteria", type=Path, default=PAIR_CRITERIA)
    ap.add_argument("--keywords", type=Path, default=KEYWORDS)
    a = ap.parse_args(argv)
    app = App(a.data, a.labels, a.pair_labels, a.criteria, a.pair_criteria, a.keywords)
    srv = make_server(app, a.port)
    rel, pair = app.modes["relevance"].labels_path, app.modes["same_event"].labels_path
    print(f"라벨 화면 http://{HOST}:{a.port}/ → {rel}, {pair} (Ctrl+C로 종료)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
