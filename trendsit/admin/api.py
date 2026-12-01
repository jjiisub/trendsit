"""관리 API의 동작(HTTP와 분리). 설정 파일(data/admin)만 쓰고 DB는 읽기 전용으로만 연다. LLM·임베딩을 부르지 않는다.

키워드(11/30 모델): 사람은 이름(name)·한 줄 설명(note)·켜짐(enabled)만 쓴다. 정의 문장·별칭은 시스템 관리 칸(managed)이고,
사람이 할 수 있는 조작은 별칭 하나 빼기(removed_aliases에 기록)·되살리기와 다시 만들기 요청(플래그)뿐이다.
"""

from __future__ import annotations

import copy
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from ..collect.fetch import Fetcher
from ..collect.keywords import KeywordMatcher
from ..core import config, overlay
from ..core.db import KST
from ..filter.rematch import _item_match
from .api_common import (  # noqa: F401 (api.X로 쓰던 이름 재노출)
    EXAMPLES,
    KEYWORD_ID,
    PREVIEW_DAYS,
    PROBE_CACHE_MAX,
    PROBE_INTERVAL,
    PROBE_TTL,
    SOURCE_ID,
    URL_MAX,
    ApiError,
    _bool,
    _now,
    _obj,
    _slug,
    _text,
    _validation,
)
from .api_sources import SourcesApi
from .api_views import ViewsApi
from .pending import PendingApi
from .store import Store


class AdminApp(SourcesApi, ViewsApi, PendingApi):
    def __init__(self, admin_dir: Path, *, config_dir: Path | None = None, db_path: Path | None = None,
                 fetcher_factory: Callable[[], Fetcher] | None = None, today: Callable[[], date] | None = None,
                 clock: Callable[[], float] = time.monotonic, probe_interval: float = PROBE_INTERVAL,
                 site_json: Path | None = None, push_dir: Path | None = None):
        self.store = Store(admin_dir)
        self.site_json = site_json or config.ROOT / "data" / "site.json"
        if push_dir is None:
            from ..push import push_dir as _pd

            push_dir = _pd()
        self.push_dir = push_dir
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
            raise ApiError(409, "설정 파일 오류", "keywords.yaml") from e

    def _sources(self, user: overlay.UserSources | None = None) -> Any:
        try:
            return overlay.build_sources(self.config_dir, user or self.store.user_sources())
        except (overlay.OverlayError, ValidationError) as e:
            raise ApiError(409, "설정 파일 오류", "sources.yaml") from e

    def _save_keywords(self, user: overlay.UserKeywords, action: str, label: str | None = None) -> str:
        try:
            overlay.build_keywords(self.config_dir, user, self.store.managed())
        except ValidationError as e:
            raise _validation(e, "keywords") from e
        except overlay.OverlayError as e:
            raise ApiError(422, str(e), "keywords") from e
        return self.store.write("keywords.yaml", user, action, label)

    def _save_sources(self, user: overlay.UserSources, action: str, label: str | None = None) -> str:
        try:
            overlay.build_sources(self.config_dir, user)
        except ValidationError as e:
            raise _validation(e, "sources") from e
        except overlay.OverlayError as e:
            raise ApiError(422, str(e), "sources") from e
        return self.store.write("sources.yaml", user, action, label)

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
            hid = self._save_keywords(user, f"키워드 추가 {kid}", f"키워드 '{name}' · 추가")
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
            what = [("사용" if cur.enabled else "사용 안 함") if "enabled" in b else "", "이름 변경" if "name" in b else "",
                    "메모 변경" if "note" in b else ""]
            hid = self._save_keywords(user, f"키워드 수정 {kid}", f"키워드 '{e.name}' · {', '.join(x for x in what if x)}")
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
            hid = self._save_keywords(user, ("키워드 기본값으로 " if e.origin == "default" else "키워드 삭제 ") + kid,
                                      f"키워드 '{e.name}' · " + ("기본값으로" if e.origin == "default" else "삭제"))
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
            hid = self._save_keywords(user, f"별칭 {'빼기' if remove else '되살리기'} {kid}",
                                      f"키워드 '{e.name}' · 별칭 '{alias}' {'삭제' if remove else '복원'}")
        return {"id": kid, "history_id": hid}

    def regenerate(self, kid: str, body: Any) -> dict[str, Any]:
        _obj(body, set())
        with self.store.locked():
            user = self.store.user_keywords()
            _, _, effs = self._keywords(user)
            e = self._find(kid, effs)
            cur = copy.deepcopy(user.keywords.get(kid) or overlay.UserKeyword())
            cur.regenerate_requested_at = _now()
            user.keywords[kid] = cur
            hid = self._save_keywords(user, f"다시 만들기 요청 {kid}", f"키워드 '{e.name}' · 별칭 다시 만들기")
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
            kw0, _, _ = self._keywords(user)
            before = {w.casefold(): w for w in kw0.exclude}
            user.exclude = overlay.ExcludeEdit(**out)
            kw1, _, _ = self._keywords(user)
            after = {w.casefold(): w for w in kw1.exclude}
            parts = [f"'{after[k]}' 추가" for k in after if k not in before] + [f"'{before[k]}' 삭제" for k in before if k not in after]
            hid = self._save_keywords(user, "제외어 수정", "제외어 " + (", ".join(parts) if parts else "변경 없음"))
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
                    elif name == "sources.yaml":
                        overlay.build_sources(self.config_dir, overlay.UserSources.model_validate(data))
                    else:
                        from ..core import overlay_more as om

                        if name == "brief.yaml":
                            config.FILES["brief.yaml"].model_validate(om.merge_brief(
                                overlay._base_raw(self.config_dir, "brief.yaml"), om.UserBrief.model_validate(data)))
                        else:
                            om.UserNotify.model_validate(data)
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
