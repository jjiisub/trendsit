"""관리 API의 동작(HTTP와 분리). 설정 파일(data/admin)만 쓰고 DB는 읽기 전용으로만 연다. LLM·임베딩을 부르지 않는다.

키워드(11/30 모델): 사람은 이름(name)·한 줄 설명(note)·켜짐(enabled)만 쓴다. 정의 문장·별칭은 시스템 관리 칸(managed)이고,
사람이 할 수 있는 조작은 별칭 하나 빼기(removed_aliases에 기록)·되살리기와 다시 만들기 요청(플래그)뿐이다.
"""

from __future__ import annotations

import copy
import hashlib
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote, urlsplit

from pydantic import ValidationError

from ..collect.fetch import Fetcher
from ..collect.keywords import KeywordMatcher
from ..core import config, overlay
from ..core.db import KST
from ..filter.rematch import _item_match
from .store import Store

KEYWORD_ID = re.compile(r"^[a-z0-9-]{2,40}$")
SOURCE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
PREVIEW_DAYS = 7
EXAMPLES = 8
PROBE_TTL = 600.0
PROBE_INTERVAL = 5.0
PROBE_CACHE_MAX = 20
URL_MAX = 2000


class ApiError(Exception):
    def __init__(self, status: int, message: str, field: str | None = None, extra: dict[str, Any] | None = None):
        self.status, self.message, self.field, self.extra = status, message, field, extra or {}
        super().__init__(message)


# ---------- 입력 검증 ----------
def _obj(body: Any, allowed: set[str], required: set[str] = frozenset()) -> dict[str, Any]:  # type: ignore[assignment]
    if not isinstance(body, dict):
        raise ApiError(422, "본문은 JSON 객체", "")
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise ApiError(422, f"알 수 없는 칸: {', '.join(unknown)}", unknown[0])
    missing = sorted(required - set(body))
    if missing:
        raise ApiError(422, "필수 칸 없음", missing[0])
    return body


def _text(v: Any, field: str, lo: int, hi: int) -> str:
    if not isinstance(v, str):
        raise ApiError(422, "문자열이어야 함", field)
    v = v.strip()
    if not lo <= len(v) <= hi:
        raise ApiError(422, f"{lo}~{hi}자", field)
    if any(unicodedata.category(c).startswith("C") for c in v):
        raise ApiError(422, "제어 문자·줄바꿈 금지", field)
    return v


def _bool(v: Any, field: str) -> bool:
    if not isinstance(v, bool):
        raise ApiError(422, "true 또는 false", field)
    return v


def _validation(e: ValidationError, prefix: str) -> ApiError:
    first = e.errors()[0]
    loc = config.loc_to_path(tuple(p for p in first["loc"] if not (isinstance(p, str) and "[" in p)))
    return ApiError(422, first["msg"].removeprefix("Value error, "), f"{prefix}.{loc}" if loc else prefix)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s if len(s) >= 2 else "kw-" + hashlib.sha1(name.encode()).hexdigest()[:6]


class AdminApp:
    def __init__(self, admin_dir: Path, *, config_dir: Path | None = None, db_path: Path | None = None,
                 fetcher_factory: Callable[[], Fetcher] | None = None, today: Callable[[], date] | None = None,
                 clock: Callable[[], float] = time.monotonic, probe_interval: float = PROBE_INTERVAL):
        self.store = Store(admin_dir)
        self.config_dir = config_dir or config.ROOT / "config"
        self.db_path = db_path if db_path is not None else config.ROOT / "data" / "trendsit.db"
        self.fetcher_factory = fetcher_factory or (lambda: Fetcher(None, use_cache=False))
        self.today = today or (lambda: datetime.now(KST).date())
        self.clock = clock
        self.probe_interval = probe_interval
        self._probe_lock = threading.Lock()
        self._last_probe = -1e9
        self._probes: dict[str, tuple[float, Any]] = {}

    # ---------- 공통 ----------
    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection | None]:
        if not self.db_path.exists():
            yield None
            return
        conn = sqlite3.connect(f"file:{quote(str(self.db_path))}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _since(self) -> str:
        return (self.today() - timedelta(days=PREVIEW_DAYS - 1)).isoformat()

    def _keywords(self, user: overlay.UserKeywords | None = None) -> tuple[Any, Any, list[overlay.EffKeyword]]:
        try:
            return overlay.build_keywords(self.config_dir, user or self.store.user_keywords(), self.store.managed())
        except (overlay.OverlayError, ValidationError) as e:
            raise ApiError(409, "저장된 키워드 덮어쓰기가 틀림(되돌리기로 고칠 것)", "keywords.yaml") from e

    def _sources(self, user: overlay.UserSources | None = None) -> Any:
        try:
            return overlay.build_sources(self.config_dir, user or self.store.user_sources())
        except (overlay.OverlayError, ValidationError) as e:
            raise ApiError(409, "저장된 소스 덮어쓰기가 틀림(되돌리기로 고칠 것)", "sources.yaml") from e

    def _save_keywords(self, user: overlay.UserKeywords, action: str) -> str:
        try:
            overlay.build_keywords(self.config_dir, user, self.store.managed())
        except ValidationError as e:
            raise _validation(e, "keywords") from e
        except overlay.OverlayError as e:
            raise ApiError(422, str(e), "keywords") from e
        return self.store.write("keywords.yaml", user, action)

    def _save_sources(self, user: overlay.UserSources, action: str) -> str:
        try:
            overlay.build_sources(self.config_dir, user)
        except ValidationError as e:
            raise _validation(e, "sources") from e
        except overlay.OverlayError as e:
            raise ApiError(422, str(e), "sources") from e
        return self.store.write("sources.yaml", user, action)

    # ---------- 상태 ----------
    def state(self) -> dict[str, Any]:
        st = overlay.status(self.store.dir, self.config_dir)
        out: dict[str, Any] = {"overlay": st, "applied": None, "pending_apply": None, "last_nightly": None,
                               "last_weekly": None, "db": False}
        with self._db() as db:
            if db is not None:
                out["db"] = True
                applied_hash = None
                for r in db.execute("SELECT id, status, started_at, finished_at, summary_json FROM runs "
                                    "WHERE kind='nightly' AND summary_json IS NOT NULL ORDER BY started_at DESC LIMIT 30"):
                    sj = _json(r["summary_json"])
                    if not sj.get("days"):  # 범위 없는 nightly(주간 실행 앞 단계)는 아무것도 적용하지 않았다
                        continue
                    ov = sj.get("config_overlay") or {}
                    applied_hash = ov.get("hash")
                    out["last_nightly"] = {"id": r["id"], "status": r["status"], "started_at": r["started_at"],
                                           "finished_at": r["finished_at"], "days": sj.get("days")}
                    out["applied"] = {"hash": applied_hash, "run_id": r["id"], "errors": ov.get("errors") or []}
                    break
                w = db.execute("SELECT id, status, started_at, finished_at FROM runs WHERE kind='weekly' "
                               "ORDER BY started_at DESC LIMIT 1").fetchone()
                out["last_weekly"] = dict(w) if w else None
                out["pending_apply"] = st["hash"] != applied_hash
        try:
            _, _, effs = self._keywords()
            src = self._sources()
        except ApiError:  # 손으로 고친 덮어쓰기가 틀려도 상태는 보여 준다(오류는 overlay.errors)
            out["counts"] = None
            return out
        out["counts"] = {
            "keywords": len(effs), "keywords_on": sum(e.enabled for e in effs),
            "keywords_pending": sum(e.enabled and e.source == "pending" for e in effs),
            "regenerate_requested": sum(e.enabled and e.regenerate_pending for e in effs),
            "sources": len(src.text) + len(src.video),
            "sources_on": sum(s.is_enabled for s in [*src.text, *src.video]),
        }
        return out

    # ---------- 키워드 ----------
    def keywords(self) -> dict[str, Any]:
        _, _, effs = self._keywords()
        stats: dict[str, tuple[int, int]] = {}
        with self._db() as db:
            if db is not None:
                for r in db.execute(
                        "SELECT k.keyword_id, COUNT(*) AS n, SUM(i.filter_status='pass') AS p FROM item_keywords k "
                        "JOIN items i ON i.id=k.item_id WHERE i.day >= ? GROUP BY k.keyword_id", (self._since(),)):
                    stats[r["keyword_id"]] = (r["n"], r["p"] or 0)
        user = self.store.user_keywords()
        rows = []
        for e in effs:
            n, p = stats.get(e.id, (0, 0))
            rows.append({
                "id": e.id, "name": e.name, "note": e.note, "enabled": e.enabled, "origin": e.origin,
                "changed": e.changed,
                "managed": {"source": e.source, "definition": e.definition, "aliases": e.aliases,
                            "removed_aliases": e.removed_aliases, "generated_at": e.generated_at,
                            "regenerate_requested_at": e.regenerate_requested_at,
                            "regenerate_pending": e.regenerate_pending},
                "last7": {"matched": n, "passed": p},
            })
        exclude_base = (overlay._base_raw(self.config_dir, "keywords.yaml").get("exclude") or [])
        return {"keywords": rows, "since": self._since(),
                "exclude": {"base": exclude_base, "add": user.exclude.add, "remove": user.exclude.remove}}

    def _find(self, kid: str, effs: list[overlay.EffKeyword]) -> overlay.EffKeyword:
        if not KEYWORD_ID.match(kid):
            raise ApiError(404, "없는 키워드")
        e = next((x for x in effs if x.id == kid), None)
        if e is None:
            raise ApiError(404, "없는 키워드")
        return e

    def _check_name(self, name: str, kid: str, effs: list[overlay.EffKeyword]) -> None:
        if any(x.id != kid and x.name.casefold() == name.casefold() for x in effs):
            raise ApiError(409, "같은 이름의 키워드가 있음", "name")

    def add_keyword(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"name", "note", "enabled", "id"}, {"name"})
        name = _text(b["name"], "name", 1, 60)
        note = _text(b["note"], "note", 0, 200) if b.get("note") is not None else None
        on = _bool(b.get("enabled", True), "enabled")
        kid = b.get("id")
        if kid is not None and (not isinstance(kid, str) or not KEYWORD_ID.match(kid)):
            raise ApiError(422, "id는 소문자·숫자·하이픈 2~40자", "id")
        with self.store.locked():
            user = self.store.user_keywords()
            _, _, effs = self._keywords(user)
            kid = kid or _slug(name)
            if any(x.id == kid for x in effs) or kid in user.keywords:
                raise ApiError(409, "같은 id의 키워드가 있음", "id")
            self._check_name(name, kid, effs)
            user.keywords[kid] = overlay.UserKeyword(name=name, note=note or None, enabled=on)
            hid = self._save_keywords(user, f"키워드 추가 {kid}")
        return {"id": kid, "history_id": hid}

    def update_keyword(self, kid: str, body: Any) -> dict[str, Any]:
        b = _obj(body, {"name", "note", "enabled"})
        if not b:
            raise ApiError(422, "바꿀 칸이 없음", "")
        with self.store.locked():
            user = self.store.user_keywords()
            _, _, effs = self._keywords(user)
            e = self._find(kid, effs)
            cur = copy.deepcopy(user.keywords.get(kid) or overlay.UserKeyword())
            if "name" in b:
                name = _text(b["name"], "name", 1, 60)
                self._check_name(name, kid, effs)
                base = next((x for x in overlay._base_keywords(
                    overlay._base_raw(self.config_dir, "keywords.yaml"), None) if x.id == kid), None)
                cur.name = None if base and name == base.canonical else name
            if "note" in b:
                cur.note = (_text(b["note"], "note", 0, 200) or None) if b["note"] is not None else None
            if "enabled" in b:
                cur.enabled = _bool(b["enabled"], "enabled")
            user.keywords[kid] = cur
            hid = self._save_keywords(user, f"키워드 수정 {kid}")
        return {"id": kid, "history_id": hid, "was": e.name}

    def delete_keyword(self, kid: str) -> dict[str, Any]:
        """사용자 항목 지우기: 기본 키워드는 기본값으로, 추가 키워드는 삭제."""
        with self.store.locked():
            user = self.store.user_keywords()
            _, _, effs = self._keywords(user)
            e = self._find(kid, effs)
            if kid not in user.keywords:
                raise ApiError(409, "기본값과 같음(지울 사용자 항목 없음)")
            del user.keywords[kid]
            hid = self._save_keywords(user, ("키워드 기본값으로 " if e.origin == "default" else "키워드 삭제 ") + kid)
        return {"id": kid, "history_id": hid, "result": "default" if e.origin == "default" else "deleted"}

    def alias(self, kid: str, body: Any, *, remove: bool) -> dict[str, Any]:
        b = _obj(body, {"alias"}, {"alias"})
        alias = _text(b["alias"], "alias", 1, 60)
        with self.store.locked():
            user = self.store.user_keywords()
            _, _, effs = self._keywords(user)
            e = self._find(kid, effs)
            cur = copy.deepcopy(user.keywords.get(kid) or overlay.UserKeyword())
            if remove:
                if alias.casefold() not in {a.casefold() for a in e.aliases}:
                    raise ApiError(422, "지금 별칭 목록에 없음", "alias")
                if len(cur.removed_aliases) >= 50:
                    raise ApiError(422, "뺀 별칭은 50개까지", "alias")
                cur.removed_aliases.append(alias)
            else:
                if alias.casefold() not in {a.casefold() for a in cur.removed_aliases}:
                    raise ApiError(422, "뺀 별칭 목록에 없음", "alias")
                cur.removed_aliases = [a for a in cur.removed_aliases if a.casefold() != alias.casefold()]
            user.keywords[kid] = cur
            hid = self._save_keywords(user, f"별칭 {'빼기' if remove else '되살리기'} {kid}")
        return {"id": kid, "history_id": hid}

    def regenerate(self, kid: str, body: Any) -> dict[str, Any]:
        _obj(body, set())
        with self.store.locked():
            user = self.store.user_keywords()
            _, _, effs = self._keywords(user)
            self._find(kid, effs)
            cur = copy.deepcopy(user.keywords.get(kid) or overlay.UserKeyword())
            cur.regenerate_requested_at = _now()
            user.keywords[kid] = cur
            hid = self._save_keywords(user, f"다시 만들기 요청 {kid}")
        return {"id": kid, "history_id": hid, "requested_at": cur.regenerate_requested_at}

    def set_exclude(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"add", "remove"})
        out = {}
        for k in ("add", "remove"):
            v = b.get(k, [])
            if not isinstance(v, list) or len(v) > 100:
                raise ApiError(422, "목록(100개까지)", k)
            out[k] = list(dict.fromkeys(_text(w, f"{k}[{i}]", 1, 30) for i, w in enumerate(v)))
        with self.store.locked():
            user = self.store.user_keywords()
            user.exclude = overlay.ExcludeEdit(**out)
            hid = self._save_keywords(user, "제외어 수정")
        return {"history_id": hid}

    def keyword_preview(self, kid: str, remove: str | None) -> dict[str, Any]:
        """지난 7일 글에서 이 키워드(지금 별칭)로 걸린 건수·예시, 별칭 하나를 뺐을 때 빠지는 건수·예시. DB 읽기만."""
        kw, _, effs = self._keywords()
        e = self._find(kid, effs)
        if remove is not None:
            remove = _text(remove, "remove", 1, 60)
            if remove.casefold() not in {a.casefold() for a in e.aliases}:
                raise ApiError(422, "지금 별칭 목록에 없음", "remove")
        others = [k for k in kw.keywords if k.id != kid]
        mine = config.Keyword(id=kid, canonical=e.name, aliases=e.aliases)
        after = config.Keyword(id=kid, canonical=e.name,
                               aliases=[a for a in e.aliases if remove is None or a.casefold() != remove.casefold()])
        full_now = KeywordMatcher(config.KeywordsConfig(keywords=[*others, mine], exclude=kw.exclude))
        full_after = KeywordMatcher(config.KeywordsConfig(keywords=[*others, after], exclude=kw.exclude))
        out: dict[str, Any] = {"keyword_id": kid, "aliases": e.aliases, "since": self._since(),
                               "until": self.today().isoformat(), "scanned": 0, "matched": 0, "matched_pass": 0,
                               "examples": [], "remove": None}
        lost: list[dict[str, Any]] = []
        flipped = 0
        with self._db() as db:
            if db is None:
                out["db"] = False
                return out
            rows = db.execute(
                "SELECT i.id, i.channel, i.title, i.summary_feed, i.day, substr(t.text, 1, 2000) AS body "
                "FROM items i LEFT JOIN item_texts t ON t.item_id = i.id WHERE i.day >= ? AND i.day <= ? "
                "ORDER BY i.day DESC, i.id DESC", (self._since(), self.today().isoformat())).fetchall()
        for r in rows:
            out["scanned"] += 1
            now = _item_match(full_now, r)
            if kid not in now.keywords:
                continue
            out["matched"] += 1
            out["matched_pass"] += now.filter_status == "pass"
            ex = {"id": r["id"], "title": r["title"], "day": r["day"], "where": now.keywords[kid],
                  "status": now.filter_status}
            if len(out["examples"]) < EXAMPLES:
                out["examples"].append(ex)
            if remove is not None:
                new = _item_match(full_after, r)
                if kid not in new.keywords:
                    lost.append(ex | {"status_after": new.filter_status})
                if now.filter_status == "pass" and new.filter_status != "pass":
                    flipped += 1
        if remove is not None:
            out["remove"] = {"alias": remove, "lost": len(lost), "pass_to_filtered": flipped,
                             "examples": lost[:EXAMPLES]}
        return out

    # ---------- 소스 ----------
    def sources(self) -> dict[str, Any]:
        src = self._sources()
        user = self.store.user_sources()
        base_ids = overlay.base_source_ids(self.config_dir)
        counts: dict[str, int] = {}
        last: dict[str, dict[str, Any]] = {}
        with self._db() as db:
            if db is not None:
                for r in db.execute("SELECT source_id, COUNT(*) AS n FROM items WHERE day >= ? GROUP BY source_id",
                                    (self._since(),)):
                    counts[r["source_id"]] = r["n"]
                for r in db.execute("SELECT f.source_id, f.day, f.status, f.n_new, f.error FROM fetch_log f JOIN "
                                    "(SELECT source_id, MAX(id) AS id FROM fetch_log GROUP BY source_id) m ON m.id=f.id"):
                    last[r["source_id"]] = {"day": r["day"], "status": r["status"], "n_new": r["n_new"],
                                            "error": (r["error"] or "")[:200] or None}
        rows = []
        for s in src.text:
            rows.append({"id": s.id, "name": s.name, "channel": "text", "type": s.fetch, "kind": s.kind,
                         "feed": s.feed, "enabled": s.is_enabled, "priority": s.priority,
                         "origin": "default" if s.id in base_ids else "added",
                         "options": {k: (v.model_dump() if hasattr(v, "model_dump") else v)
                                     for k in overlay.OPTION_KEYS if (v := getattr(s, k)) is not None},
                         "changed": s.id in user.enabled or s.id in user.priority or s.id in user.options,
                         "last7": counts.get(s.id, 0), "last_fetch": last.get(s.id)})
        for v in src.video:
            rows.append({"id": v.id, "name": v.name, "channel": "video", "type": "youtube_channel", "kind": "video",
                         "feed": v.feed, "enabled": v.is_enabled, "priority": v.priority,
                         "origin": "default" if v.id in base_ids else "added", "options": {},
                         "changed": v.id in user.enabled or v.id in user.priority,
                         "last7": counts.get(v.id, 0), "last_fetch": last.get(v.id)})
        rows.append({"id": "github_trending", "name": "GitHub 트렌딩", "channel": "github", "type": "github_trending",
                     "feed": src.github.trending.url, "enabled": True, "origin": "default", "fixed": True,
                     "last7": None, "last_fetch": last.get("github_trending")})
        rows.append({"id": "github_releases", "name": "GitHub 릴리스", "channel": "github", "type": "github_releases",
                     "tracked": [t.repo for t in src.github.tracked], "tracked_added": user.tracked.add,
                     "enabled": True, "origin": "default", "fixed": True, "last7": counts.get("github_releases", 0),
                     "last_fetch": last.get("github_releases")})
        return {"sources": rows, "since": self._since()}

    def patch_source(self, sid: str, body: Any) -> dict[str, Any]:
        b = _obj(body, {"enabled", "priority", "options"})
        if not b:
            raise ApiError(422, "바꿀 칸이 없음", "")
        if not SOURCE_ID.match(sid):
            raise ApiError(404, "없는 소스")
        with self.store.locked():
            user = self.store.user_sources()
            src = self._sources(user)
            entry = next((s for s in [*src.text, *src.video] if s.id == sid), None)
            if entry is None:
                if sid in ("github_trending", "github_releases"):
                    raise ApiError(422, "GitHub 소스는 끄거나 바꿀 수 없음", "")
                raise ApiError(404, "없는 소스")
            if "enabled" in b:
                user.enabled[sid] = _bool(b["enabled"], "enabled")
            if "priority" in b:
                if b["priority"] not in overlay.PRIORITIES:
                    raise ApiError(422, "high | normal | low", "priority")
                user.priority[sid] = b["priority"]
            if "options" in b:
                user.options[sid] = {**user.options.get(sid, {}), **self._options(entry, b["options"])}
            hid = self._save_sources(user, f"소스 수정 {sid}")
        return {"id": sid, "history_id": hid}

    @staticmethod
    def _options(entry: Any, opts: Any) -> dict[str, Any]:
        if not isinstance(opts, dict) or not opts:
            raise ApiError(422, "객체여야 함", "options")
        fetch = getattr(entry, "fetch", None)
        allowed = {"request_interval_s"} if fetch is not None else set()
        if fetch in ("arxiv", "hackernews"):
            allowed.add(fetch)
        bad = sorted(set(opts) - allowed)
        if bad:
            raise ApiError(422, "이 유형에서 바꿀 수 없는 칸", f"options.{bad[0]}")
        for k, v in opts.items():
            if k != "request_interval_s" and not isinstance(v, dict):
                raise ApiError(422, "객체여야 함", f"options.{k}")
        return dict(opts)

    # ---------- 시험 수집·추가 ----------
    def probe(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"url"}, {"url"})
        url = b["url"]
        if not isinstance(url, str) or not 1 <= len(url) <= URL_MAX or any(c.isspace() for c in url):
            raise ApiError(422, f"주소는 공백 없는 {URL_MAX}자 이하", "url")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as e:
            raise ApiError(422, "주소 형식 오류", "url") from e
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ApiError(422, "http 또는 https 주소만", "url")
        if port not in (None, 80, 443):
            raise ApiError(422, "포트는 80·443만", "url")
        if parts.username or parts.password:
            raise ApiError(422, "주소에 사용자 정보 금지", "url")
        if not self._probe_lock.acquire(blocking=False):
            raise ApiError(429, "다른 시험 수집이 진행 중")
        try:
            wait = self.probe_interval - (self.clock() - self._last_probe)
            if wait > 0:
                raise ApiError(429, f"시험 수집은 {self.probe_interval:g}초에 1번", extra={"retry_after": round(wait, 1)})
            self._last_probe = self.clock()
            from ..collect.probe import Prober

            kw, _, _ = self._keywords()
            fetcher = self.fetcher_factory()
            try:
                result = Prober(fetcher, sources=self._sources(), keywords=kw).probe(url)
            finally:
                fetcher.close()
        finally:
            self._probe_lock.release()
        pid = secrets.token_urlsafe(12)
        now = self.clock()
        self._probes = {k: v for k, v in self._probes.items() if v[0] > now}
        while len(self._probes) >= PROBE_CACHE_MAX:
            self._probes.pop(next(iter(self._probes)))
        self._probes[pid] = (now + PROBE_TTL, result)
        return {"probe_id": pid, "expires_in": int(PROBE_TTL), "result": asdict(result)}

    def add_source(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"probe_id", "id", "name", "kind", "options"}, {"probe_id"})
        pid = b["probe_id"]
        hit = self._probes.get(pid) if isinstance(pid, str) else None
        if hit is None or hit[0] <= self.clock():
            raise ApiError(410, "시험 수집 결과가 없거나 10분이 지남(다시 시험 수집)", "probe_id")
        result = hit[1]
        if not result.registrable or not result.suggested:
            raise ApiError(422, "등록 불가: " + ("; ".join(result.reasons) or "판별 결과 없음"), "probe_id")
        sug = copy.deepcopy(result.suggested)
        with self.store.locked():
            user = self.store.user_sources()
            src = self._sources(user)
            ids = {s.id for s in [*src.text, *src.video]}
            if "github.tracked" in sug:
                if set(b) - {"probe_id"}:
                    raise ApiError(422, "추적 레포는 바꿀 칸이 없음", sorted(set(b) - {"probe_id"})[0])
                repos = [t["repo"] for t in sug["github.tracked"]]
                have = {t.repo for t in src.github.tracked}
                if any(r in have for r in repos):
                    raise ApiError(409, "이미 추적 중인 레포", "")
                user.tracked.add += repos
                user.tracked.remove = [r for r in user.tracked.remove if r not in repos]
                sid, what = repos[0], "추적 레포 추가"
            else:
                video = "video" in sug
                entry = sug["video"] if video else sug
                if "id" in b:
                    if not isinstance(b["id"], str) or not SOURCE_ID.match(b["id"]):
                        raise ApiError(422, "id는 소문자·숫자·_·- 2~40자", "id")
                    entry["id"] = b["id"]
                if "name" in b:
                    entry["name"] = _text(b["name"], "name", 1, 80)
                if not entry.get("name"):
                    raise ApiError(422, "이름이 필요함", "name")
                if "kind" in b:
                    if video or b["kind"] not in ("primary", "curation", "news"):
                        raise ApiError(422, "primary | curation | news (글 소스만)", "kind")
                    entry["kind"] = b["kind"]
                if "options" in b:
                    if video:
                        raise ApiError(422, "영상 소스는 유형별 설정이 없음", "options")
                    for k, v in self._options(SimpleNamespace(fetch=entry.get("fetch")), b["options"]).items():
                        entry[k] = {**(entry.get(k) or {}), **v} if isinstance(v, dict) else v
                sid = entry["id"]
                if not SOURCE_ID.match(sid):
                    raise ApiError(422, "id는 소문자·숫자·_·- 2~40자", "id")
                if sid in ids or sid in ("github_trending", "github_releases"):
                    raise ApiError(409, "같은 id의 소스가 있음", "id")
                entry["enabled"] = True  # 사람이 직접 추가한 소스는 켠 채로(새 유형의 기본 꺼짐은 저장소 기본값에만)
                (user.added_video if video else user.added_text).append(entry)
                what = "소스 추가"
            hid = self._save_sources(user, f"{what} {sid}")
        self._probes.pop(pid, None)
        return {"id": sid, "history_id": hid}

    def delete_source(self, sid: str) -> dict[str, Any]:
        if not SOURCE_ID.match(sid):
            raise ApiError(404, "없는 소스")
        with self.store.locked():
            user = self.store.user_sources()
            added = [x for x in user.added_text if x.get("id") == sid] + [x for x in user.added_video if x.get("id") == sid]
            if not added:
                if sid in overlay.base_source_ids(self.config_dir) or sid in ("github_trending", "github_releases"):
                    raise ApiError(409, "기본 소스는 지울 수 없음(끄기만)")
                raise ApiError(404, "없는 소스")
            user.added_text = [x for x in user.added_text if x.get("id") != sid]
            user.added_video = [x for x in user.added_video if x.get("id") != sid]
            for d in (user.enabled, user.priority, user.options):
                d.pop(sid, None)
            hid = self._save_sources(user, f"소스 삭제 {sid}")
        return {"id": sid, "history_id": hid}

    # ---------- 이력 ----------
    def history(self) -> dict[str, Any]:
        return {"history": self.store.history()}

    def revert(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"id"}, {"id"})
        hid = b["id"]
        if not isinstance(hid, str):
            raise ApiError(422, "문자열이어야 함", "id")
        with self.store.locked():
            try:
                name, text = self.store.content_at(hid)
            except KeyError as e:
                raise ApiError(404, "없는 이력") from e
            if text:  # 되돌린 결과도 검증(틀린 상태로는 되돌리지 않음)
                import yaml

                try:
                    data = yaml.safe_load(text) or {}
                    if name == "keywords.yaml":
                        overlay.build_keywords(self.config_dir, overlay.UserKeywords.model_validate(data),
                                               self.store.managed())
                    else:
                        overlay.build_sources(self.config_dir, overlay.UserSources.model_validate(data))
                except (yaml.YAMLError, ValidationError, overlay.OverlayError) as e:
                    raise ApiError(422, "그 이력으로 되돌리면 설정이 틀림", "id") from e
            row = self.store.revert(hid)
        return {"reverted": row["id"], "file": row["file"]}


def _json(raw: str | None) -> dict[str, Any]:
    import json

    try:
        v = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return v if isinstance(v, dict) else {}
