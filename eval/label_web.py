"""사람 라벨 웹 화면(아이폰 Safari 우선). 지금은 관련성 하나, 모드를 더할 수 있게 MODES로 나눈다.

    uv run python -m eval.label_web [--port 8789] [--todo …] [--labels …] [--snapshot …]

- 127.0.0.1에만 바인딩한다(앞단 Cloudflare Access가 인증. 앱 자체 인증 없음)
- GET /            화면 하나(eval/label_web.html, 인라인 CSS·JS)
- GET /api/state   표시용 필드만. 점수·필터 결정·글 카드 relevance·층은 넣지 않는다
- POST /api/label  {item_id, label, keyword_ids, tag, why, unsure, bad_body} 저장·수정
- DELETE /api/label?item_id=… 또는 POST /api/label/delete {item_id}  라벨 지우기
- 기록은 CLI(eval/label.py)와 같은 파일·같은 열. 고치면 그 줄을 바꿔 임시 파일로 쓴 뒤 교체한다
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import label as cli
from .relevance_common import (
    CRITERIA,
    KEYWORDS,
    LABEL_COLUMNS,
    LABELS_DIR,
    SNAPSHOTS_DIR,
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


class Invalid(ValueError):
    pass


def criteria_summary(text: str) -> dict[str, Any]:
    """기준 문서에서 한 화면 요약: 1장 첫 문장, 3장 번호 목록, 2.1절 목록."""
    defin = _section(text, r"^## 1\.").strip()
    first = re.split(r"(?<=다\.)\s", defin, maxsplit=1)[0] if defin else ""
    steps = re.findall(r"^\d+\.\s+(.*)$", _section(text, r"^## 3\."), flags=re.M)
    m = re.search(r"^### 2\.1.*?$(.*?)(?=^#{2,3} |\Z)", text, flags=re.M | re.S)
    interp = re.findall(r"^- (.*)$", m.group(1), flags=re.M) if m else []
    return {"definition": first, "steps": steps, "interpretations": interp}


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


class RelevanceMode:
    """관련성 k/d 라벨. 행 만들기·완료 판정은 CLI(RelevanceLabeler)를 그대로 쓴다."""

    name = "relevance"

    def __init__(self, todo_path: Path, snap_path: Path, labels_path: Path, criteria: Path = CRITERIA,
                 keywords: Path = KEYWORDS, split: str = "dev"):
        with todo_path.open(encoding="utf-8", newline="") as f:
            self.todo = sorted(csv.DictReader(f), key=lambda r: int(r.get("order") or 0))
        self.snap = load_snapshot(snap_path)
        missing = [t["item_id"] for t in self.todo if int(t["item_id"]) not in self.snap]
        if missing:
            raise SystemExit(f"스냅숏에 없는 글 {len(missing)}건: {', '.join(missing[:10])}")
        self.by_id = {t["item_id"]: t for t in self.todo}
        self.labels_path, self.criteria_path, self.split = labels_path, criteria, split
        self.keywords = keyword_ids(keywords)
        self.kw_help = keyword_help(criteria)
        sec = _rows(_section(criteria.read_text(encoding="utf-8"), r"키워드 표"))
        self.kw_def = {r[0].strip("`").strip(): r[1] for r in sec if len(r) >= 2}  # 정의(filter.yaml) 열
        self.tags = drop_tags(criteria)
        self.cli = cli.RelevanceLabeler(cli.IO(io.StringIO(), io.StringIO(), 80), self.todo, self.snap, labels_path,
                                        self.keywords, self.kw_help, self.tags, criteria_version(criteria), split,
                                        opener=lambda _u: None)
        self.lock = threading.Lock()

    # ---------- 읽기 ----------
    def item_view(self, t: dict[str, str]) -> dict[str, Any]:
        """화면에 보일 필드만 고른다(화이트리스트). 숨길 필드는 여기서 빠진다."""
        rec = self.snap[int(t["item_id"])]
        head = (rec.get("text_head") or "").strip()
        body = head or (rec.get("summary_feed") or "").strip()
        kind = "설명" if rec.get("channel") == "video" else ("본문" if head else "피드 요약")
        return {"id": int(rec["id"]), "order": int(t.get("order") or 0), "title": rec["title"],
                "source": rec["source"], "date": cli._date(rec.get("published_at") or ""), "lang": rec["lang"],
                "body": re.sub(r"\s+", " ", body[:cli.BODY_CHARS]).strip(), "body_kind": kind, "url": rec["url"]}

    def label_rows(self) -> tuple[list[str], list[dict[str, str]]]:
        if not self.labels_path.exists():
            return list(LABEL_COLUMNS), []
        with self.labels_path.open(encoding="utf-8", newline="") as f:
            r = csv.DictReader(f)
            return list(r.fieldnames or LABEL_COLUMNS), list(r)

    def labels_view(self) -> dict[str, dict[str, Any]]:
        out = {}
        for r in self.label_rows()[1]:
            if cli._is_done_row(r, self.split) and r["item_id"] in self.by_id:
                out[r["item_id"]] = {"label": r["label"], "keyword_ids": [x for x in r["keyword_ids"].split(";") if x],
                                     "tag": [x for x in r["tag"].split(";") if x], "why": r["why"],
                                     "labeled_at": r["labeled_at"]}
        return out

    def state(self) -> dict[str, Any]:
        text = self.criteria_path.read_text(encoding="utf-8")
        return {"mode": self.name, "split": self.split, "labels_file": self.labels_path.name,
                "items": [self.item_view(t) for t in self.todo], "labels": self.labels_view(),
                "keywords": [{"id": k, "help": self.kw_help.get(k, ""), "def": self.kw_def.get(k, "")}
                             for k in self.keywords],
                "tags": [{"tag": t, "def": d} for t, d in self.tags], "bad_body_tag": BAD_BODY,
                "unsure_limit": cli.UNSURE_LIMIT,
                "criteria": {"name": self.criteria_path.name, "version": criteria_version(self.criteria_path),
                             "text": text, "summary": criteria_summary(text)}}

    # ---------- 쓰기 ----------
    def validate(self, body: dict[str, Any]) -> tuple[str, str, list[str], list[str], str]:
        item_id = str(body.get("item_id", "")).strip()
        if item_id not in self.by_id:
            raise Invalid("목록에 없는 글")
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
        why = re.sub(r"\s+", " ", str(body.get("why") or "")).strip()
        unsure = bool(body.get("unsure")) or why.endswith("?")
        why = why.rstrip("? ").strip()
        if not why:
            raise Invalid("이유 한 줄 필수")
        if unsure:
            why += " ?"
        return item_id, lab, kws, tags, why

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        item_id, lab, kws, tags, why = self.validate(body)
        item = self.by_id[item_id]
        new = self.cli.row(item, self.snap[int(item_id)], lab, kws, why, tags)
        with self.lock:
            fields, rows = self.label_rows()
            for c in LABEL_COLUMNS:
                if c not in fields:
                    fields.append(c)
            idx = [i for i, r in enumerate(rows) if r["item_id"] == item_id and cli._is_done_row(r, self.split)]
            if idx:
                rows[idx[0]] = new
                rows = [r for i, r in enumerate(rows) if i not in idx[1:]]
            else:
                rows.append(new)
            rewrite(self.labels_path, fields, rows)
        return {"ok": True, "item_id": item_id, "replaced": bool(idx), "label": self.labels_view()[item_id]}

    def delete(self, item_id: str) -> dict[str, Any]:
        item_id = str(item_id).strip()
        if item_id not in self.by_id:
            raise Invalid("목록에 없는 글")
        with self.lock:
            fields, rows = self.label_rows()
            keep = [r for r in rows if not (r["item_id"] == item_id and cli._is_done_row(r, self.split))]
            if len(keep) != len(rows):
                rewrite(self.labels_path, fields, keep)
        return {"ok": True, "item_id": item_id, "deleted": len(rows) - len(keep)}


MODES = {"relevance": RelevanceMode}  # 나중에 글 쌍(같은 사건) 모드를 여기에 더한다


class Handler(BaseHTTPRequestHandler):
    mode: RelevanceMode  # make_server가 채운다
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

    def handle_api(self, fn: Any) -> None:
        try:
            self.json(200, fn())
        except Invalid as e:
            self.json(400, {"ok": False, "error": str(e)})

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self.send(200, HTML.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self.handle_api(self.mode.state)
        else:
            self.json(404, {"ok": False, "error": "없음"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/label":
            self.handle_api(lambda: self.mode.save(self.read_json()))
        elif path == "/api/label/delete":
            self.handle_api(lambda: self.mode.delete(self.read_json().get("item_id", "")))
        else:
            self.json(404, {"ok": False, "error": "없음"})

    def do_DELETE(self) -> None:
        u = urlparse(self.path)
        if u.path == "/api/label":
            self.handle_api(lambda: self.mode.delete((parse_qs(u.query).get("item_id") or [""])[0]))
        else:
            self.json(404, {"ok": False, "error": "없음"})


def make_server(mode: RelevanceMode, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"mode": mode})
    return ThreadingHTTPServer((HOST, port), handler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="사람 라벨 웹 화면(관련성)")
    ap.add_argument("--port", type=int, default=8789)
    ap.add_argument("--todo", type=Path, default=LABELS_DIR / "relevance_v1_dev.todo.csv")
    ap.add_argument("--snapshot", type=Path, default=None, help="없으면 todo 이름의 스냅숏")
    ap.add_argument("--labels", type=Path, default=LABELS_DIR / "relevance_v1.csv")
    ap.add_argument("--split", default="dev")
    ap.add_argument("--criteria", type=Path, default=CRITERIA)
    ap.add_argument("--keywords", type=Path, default=KEYWORDS)
    a = ap.parse_args(argv)
    snap = a.snapshot or SNAPSHOTS_DIR / a.todo.name.removesuffix(".todo.csv") / "items.jsonl"
    for p in (a.todo, snap):
        if not p.exists():
            print(f"없음: {p} (먼저 uv run python -m eval.relevance_sample)")
            return 1
    mode = RelevanceMode(a.todo, snap, a.labels, a.criteria, a.keywords, a.split)
    srv = make_server(mode, a.port)
    print(f"라벨 화면 http://{HOST}:{a.port}/ → {a.labels} (Ctrl+C로 종료)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
