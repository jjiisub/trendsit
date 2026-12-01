"""관리 폴더(data/admin) 쓰기: 원자적 교체, 바꿀 때마다 직전 내용을 이력에 남김, 되돌리기.

파일 이름은 코드 상수(overlay.USER_FILES)만 쓴다. 사용자 입력으로 경로를 만들지 않는다.
이력: history/index.jsonl(한 줄 = {id, file, at, action, existed}) + history/<id>.yaml(직전 내용). 최근 KEEP개만.
"""

from __future__ import annotations

import fcntl
import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..core import overlay
from ..core.db import KST

KEEP = 50
KIND = {"keywords.yaml": "키워드·제외어", "sources.yaml": "소스", "brief.yaml": "정렬·토픽 수", "notify.yaml": "알림"}
HISTORY_ID = re.compile(r"^\d{8}T\d{6}-\d{3}$")


class Store:
    def __init__(self, d: Path, keep: int = KEEP):
        self.dir = d
        self.keep = keep
        self._lock = threading.Lock()
        self._seq = 0

    # ---------- 읽기 ----------
    def user_keywords(self) -> overlay.UserKeywords:
        return overlay.read_user_keywords(self.dir) or overlay.UserKeywords()

    def managed(self) -> overlay.ManagedKeywords | None:
        return overlay.read_managed(self.dir)

    def user_sources(self) -> overlay.UserSources:
        return overlay.read_user_sources(self.dir) or overlay.UserSources()

    # ---------- 쓰기 ----------
    @contextmanager
    def locked(self) -> Iterator[None]:
        """프로세스 안(스레드) + 파일 잠금. 읽고-고치고-쓰기 전체를 감싼다."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._lock, open(self.dir / ".lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def write(self, name: str, model: Any, action: str, label: str | None = None) -> str:
        """잠금 안에서 부른다. 직전 내용을 이력에 남기고 교체. 이력 id를 돌려준다.
        action = 기록용(영문 id 포함), label = 화면에 보이는 한 줄(무엇 · 어떻게, 내부 id 없음)."""
        if name not in overlay.USER_FILES:
            raise ValueError(name)
        hid = self._snapshot(name, action, label)
        overlay.write_atomic(self.dir / name, overlay.dump_yaml(model.model_dump(exclude_defaults=True)))
        return hid

    def _snapshot(self, name: str, action: str, label: str | None = None) -> str:
        hist = self.dir / "history"
        hist.mkdir(parents=True, exist_ok=True)
        self._seq = (self._seq + 1) % 1000
        hid = f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{self._seq:03d}"
        cur = self.dir / name
        existed = cur.exists()
        (hist / f"{hid}.yaml").write_text(cur.read_text(encoding="utf-8") if existed else "", encoding="utf-8")
        line = {"id": hid, "file": name, "at": datetime.now(UTC).isoformat(timespec="seconds"), "action": action,
                "existed": existed}
        if label:
            line["label"] = label
        with open(hist / "index.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        self._prune()
        return hid

    def _prune(self) -> None:
        rows = self._index()
        if len(rows) <= self.keep:
            return
        drop, keep = rows[: len(rows) - self.keep], rows[len(rows) - self.keep:]
        for r in drop:
            (self.dir / "history" / f"{r['id']}.yaml").unlink(missing_ok=True)
        overlay.write_atomic(self.dir / "history" / "index.jsonl",
                             "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep))

    def _index(self) -> list[dict[str, Any]]:
        p = self.dir / "history" / "index.jsonl"
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def history(self) -> list[dict[str, Any]]:
        """최근 것부터."""
        return list(reversed(self._index()))

    def revert(self, hid: str) -> dict[str, Any]:
        """이력 hid가 기록한 '바꾸기 전' 내용으로 그 파일을 되돌린다(되돌리기도 이력에 남는다). 잠금 안에서 부른다."""
        if not HISTORY_ID.match(hid):
            raise KeyError(hid)
        row = next((r for r in self._index() if r.get("id") == hid), None)
        if row is None or row.get("file") not in overlay.USER_FILES:
            raise KeyError(hid)
        content = (self.dir / "history" / f"{hid}.yaml").read_text(encoding="utf-8")
        name = row["file"]
        at = datetime.fromisoformat(row["at"]).astimezone(KST)
        self._snapshot(name, f"되돌리기 {hid}", f"{KIND.get(name, '설정')} 변경 되돌림({at.month}/{at.day} {at:%H:%M})")
        target = self.dir / name
        if row.get("existed"):
            overlay.write_atomic(target, content)
        else:
            target.unlink(missing_ok=True)
        return row

    def content_at(self, hid: str) -> tuple[str, str | None]:
        """(파일 이름, 그 이력의 내용 또는 None=파일 없음). 되돌리기 전 검증용."""
        row = next((r for r in self._index() if r.get("id") == hid), None) if HISTORY_ID.match(hid) else None
        if row is None or row.get("file") not in overlay.USER_FILES:
            raise KeyError(hid)
        text = (self.dir / "history" / f"{hid}.yaml").read_text(encoding="utf-8")
        return row["file"], (text if row.get("existed") else None)
