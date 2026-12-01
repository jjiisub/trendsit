"""관리 API의 소스 부분(목록·수정·시험 수집·추가·삭제). api.py에서 나눠 옮겼고 AdminApp이 상속한다.

self.store·config_dir·fetcher_factory·clock·probe_interval·_probe_lock·_last_probe·_probes와
_db·_since·_keywords·_sources·_save_sources는 AdminApp이 준다.
"""

from __future__ import annotations

import copy
import secrets
from dataclasses import asdict
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from ..core import overlay
from .api_common import PROBE_CACHE_MAX, PROBE_TTL, SOURCE_ID, URL_MAX, ApiError, _bool, _obj, _text

PRIO_KO = {"high": "높음", "normal": "보통", "low": "낮음"}


class SourcesApi:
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
        wk = self.source_week() if hasattr(self, "source_week") else {}
        for r in rows:
            r["week"] = (wk.get("by") or {}).get(r["id"])
        return {"sources": rows, "since": self._since(), "week": wk.get("week")}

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
            what = [("사용" if b["enabled"] else "사용 안 함") if "enabled" in b else "",
                    f"우선순위 {PRIO_KO[b['priority']]}" if "priority" in b else "", "수집 설정 변경" if "options" in b else ""]
            hid = self._save_sources(user, f"소스 수정 {sid}", f"{entry.name} · {', '.join(x for x in what if x)}")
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
            hid = self._save_sources(user, f"{what} {sid}",
                                     f"{sid if 'github.tracked' in sug else entry['name']} · " + ("추적 레포 추가" if "github.tracked" in sug else "소스 추가"))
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
            hid = self._save_sources(user, f"소스 삭제 {sid}", f"{added[0].get('name') or sid} · 소스 삭제")
        return {"id": sid, "history_id": hid}
