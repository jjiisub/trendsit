"""적용 대기 = 마지막 실행이 가져간 설정과 지금 설정의 차이(항목 단위 순변경). 되돌리기도 항목 단위.

12/2 리뷰: 이력을 늘어놓으면 되돌림이 새 줄로 쌓이고, 파일 전체로 되돌리면 같은 파일의 다른 변경까지 사라졌다.
기준(그 실행 때의 내용) = 그 실행 뒤 첫 이력의 "바꾸기 전" 내용. 이력이 없으면 지금 파일이 곧 기준(대기 없음).
키워드·제외어·소스·알림은 마지막 범위 있는 nightly, 정렬·토픽 수(brief.yaml)는 마지막 weekly가 기준 시각이다.
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

import yaml
from pydantic import ValidationError

from ..core import overlay
from ..core.db import KST
from .api_common import ApiError, _obj

PRIO_KO = {"high": "높음", "normal": "보통", "low": "낮음"}
NAMES_NOTIFY = {"on_publish": "브리핑 도착", "on_nightly_failure": "실행 실패"}
RANK_NAMES = (("relevance", "관련성"), ("sources", "언급한 곳 수"), ("articles", "다룬 글 수"), ("interest", "관심사 유사도"),
              ("recency", "최신성"), ("priority", "소스 우선순위"))


def baseline(store: Any, name: str, mark: str) -> dict[str, Any] | None:
    """mark(그 실행 시작 시각, KST iso) 뒤 첫 이력의 '바꾸기 전' 내용. 이력이 없으면 None(= 지금과 같음)."""
    rows = [r for r in reversed(store.history()) if r.get("file") == name
            and datetime.fromisoformat(r["at"]).astimezone(KST).isoformat(timespec="seconds") > mark]
    if not rows:
        return None
    text = (store.dir / "history" / f"{rows[0]['id']}.yaml").read_text(encoding="utf-8")
    return (yaml.safe_load(text) or {}) if rows[0].get("existed") else {}


def current(store: Any, name: str) -> dict[str, Any]:
    p = store.dir / name
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def _eff_exclude(raw: dict[str, Any], base_words: list[str]) -> dict[str, str]:
    ex = raw.get("exclude") or {}
    gone = {w.casefold() for w in ex.get("remove") or []}
    out = {w.casefold(): w for w in base_words if w.casefold() not in gone}
    out |= {w.casefold(): w for w in ex.get("add") or [] if w.casefold() not in gone}
    return out


def diffs(name: str, base: dict[str, Any], cur: dict[str, Any], ctx: dict[str, Any]) -> list[tuple[str, str]]:
    """(항목 키, 화면 문구) 목록. ctx = 이름표(kw: id→이름, src: id→이름, exclude_base: 저장소 기본 제외어)."""
    out: list[tuple[str, str]] = []
    if name == "keywords.yaml":
        b, c = base.get("keywords") or {}, cur.get("keywords") or {}
        for kid in sorted(set(b) | set(c)):
            x, y = b.get(kid) or {}, c.get(kid) or {}
            if x == y:
                continue
            nm = y.get("name") or x.get("name") or ctx["kw"].get(kid, kid)
            parts = []
            if kid not in ctx["kw_base"] and (kid in b) != (kid in c):
                parts.append("추가" if kid in c else "삭제")
            else:
                if x.get("enabled", True) != y.get("enabled", True):
                    parts.append("사용" if y.get("enabled", True) else "사용 안 함")
                if x.get("name") != y.get("name"):
                    parts.append("이름 변경")
                if x.get("note") != y.get("note"):
                    parts.append("메모 변경")
                if x.get("removed_aliases") != y.get("removed_aliases"):
                    parts.append("같은 말 변경")
                if x.get("regenerate_requested_at") != y.get("regenerate_requested_at"):
                    parts.append("같은 말 다시 만들기")
            out.append((f"kw:{kid}", f"키워드 '{nm}' · {', '.join(parts) or '변경'}"))
        eb, ec = _eff_exclude(base, ctx["exclude_base"]), _eff_exclude(cur, ctx["exclude_base"])
        for k in sorted(set(eb) ^ set(ec)):
            out.append((f"ex:{k}", f"제외어 '{ec.get(k) or eb.get(k)}' · {'추가' if k in ec else '삭제'}"))
    elif name == "sources.yaml":
        for fld, how in (("enabled", lambda v: "사용" if v else "사용 안 함"),
                         ("priority", lambda v: f"우선순위 {PRIO_KO.get(v or 'normal', v)}"),
                         ("options", lambda v: "수집 설정 변경")):
            b, c = base.get(fld) or {}, cur.get(fld) or {}
            dflt = True if fld == "enabled" else "normal" if fld == "priority" else None
            for sid in sorted(set(b) | set(c)):
                if b.get(sid, dflt) != c.get(sid, dflt):
                    v = c.get(sid, dflt)
                    out.append((f"{fld}:{sid}", f"소스 '{ctx['src'].get(sid, sid)}' · {how(v)}"))
        for lst in ("added_text", "added_video"):
            b = {x.get("id"): x for x in base.get(lst) or []}
            c = {x.get("id"): x for x in cur.get(lst) or []}
            for sid in sorted(set(b) ^ set(c)):
                nm = (c.get(sid) or b.get(sid) or {}).get("name") or sid
                out.append((f"{lst}:{sid}", f"소스 '{nm}' · {'추가' if sid in c else '삭제'}"))
        bt, ct = base.get("tracked") or {}, cur.get("tracked") or {}
        if bt != ct:
            out.append(("tracked", "추적 레포 변경"))
    elif name == "brief.yaml":
        if base.get("topics_max") != cur.get("topics_max"):
            out.append(("topics_max", f"토픽 수 · {cur.get('topics_max') or ctx['topics_base']}개"))
        if base.get("rank") != cur.get("rank"):
            r = cur.get("rank") or {}
            w = r.get("weights") or {}
            txt = ("직접 설정 " + " · ".join(f"{n} {w.get(k, 0)}" for k, n in RANK_NAMES)) if r.get("mode") == "weighted" else "기본값"
            out.append(("rank", f"정렬 기준 · {txt}"))
    elif name == "notify.yaml":
        for k, n in NAMES_NOTIFY.items():
            if base.get(k) != cur.get(k):
                out.append((k, f"알림 '{n}' · {'사용' if cur.get(k) else '사용 안 함'}"))
    return out


def revert_key(name: str, key: str, base: dict[str, Any], cur: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """그 항목만 기준 값으로 돌린 새 내용(다른 항목은 그대로)."""
    new = copy.deepcopy(cur)
    kind, _, rest = key.partition(":")

    def put(d: dict[str, Any], sub: str, k: str, src: dict[str, Any]) -> None:
        tgt = d.setdefault(sub, {})
        if k in (src.get(sub) or {}):
            tgt[k] = copy.deepcopy(src[sub][k])
        else:
            tgt.pop(k, None)

    if name == "keywords.yaml" and kind == "kw":
        put(new, "keywords", rest, base)
    elif name == "keywords.yaml" and kind == "ex":
        bex, ex = base.get("exclude") or {}, new.setdefault("exclude", {})
        for lst in ("add", "remove"):
            keep = [w for w in ex.get(lst) or [] if w.casefold() != rest]
            keep += [w for w in bex.get(lst) or [] if w.casefold() == rest]
            ex[lst] = keep
    elif name == "sources.yaml" and kind in ("enabled", "priority", "options"):
        put(new, kind, rest, base)
    elif name == "sources.yaml" and kind in ("added_text", "added_video"):
        new[kind] = [x for x in new.get(kind) or [] if x.get("id") != rest]
        new[kind] += [copy.deepcopy(x) for x in base.get(kind) or [] if x.get("id") == rest]
    elif name == "sources.yaml" and key == "tracked":
        new["tracked"] = copy.deepcopy(base.get("tracked") or {})
    elif name in ("brief.yaml", "notify.yaml"):
        if key in base:
            new[key] = copy.deepcopy(base[key])
        else:
            new.pop(key, None)
    else:
        raise KeyError(key)
    return new


def model_for(name: str) -> Any:
    from ..core import overlay_more as om

    return {"keywords.yaml": overlay.UserKeywords, "sources.yaml": overlay.UserSources,
            "brief.yaml": om.UserBrief, "notify.yaml": om.UserNotify}[name]


class PendingApi:
    """AdminApp이 상속한다(state·_keywords·_sources·_save_*·store·config_dir를 준다)."""

    def _marks(self) -> dict[str, str]:
        st = self.state()
        night = (st.get("last_nightly") or {}).get("started_at") or ""
        week = (st.get("last_weekly") or {}).get("started_at") or ""
        return {n: (week if n == "brief.yaml" else night) for n in overlay.USER_FILES}

    def _pending_ctx(self) -> dict[str, Any]:
        _, _, effs = self._keywords()
        kraw = overlay._base_raw(self.config_dir, "keywords.yaml")
        src = self._sources()
        brief = overlay._base_raw(self.config_dir, "brief.yaml")
        return {"kw": {e.id: e.name for e in effs}, "kw_base": {k["id"] for k in kraw.get("keywords") or []},
                "exclude_base": list(kraw.get("exclude") or []),
                "src": {s.id: s.name for s in [*src.text, *src.video]},
                "topics_base": brief["select"]["topics"]["max"]}

    def pending(self) -> list[dict[str, Any]]:
        """적용 대기: 마지막 실행이 가져간 설정과 지금 설정의 항목 단위 차이(pending.py). 키워드·제외어·소스·알림은 다음 밤 실행,
        정렬·토픽 수는 다음 주간 발행. 서로 상쇄된 변경과 되돌림은 나오지 않는다."""
        marks, ctx, out = self._marks(), self._pending_ctx(), []
        for name in overlay.USER_FILES:
            base = baseline(self.store, name, marks[name])
            if base is None:
                continue
            for key, label in diffs(name, base, current(self.store, name), ctx):
                when = "week" if name == "brief.yaml" or key.startswith("priority:") else "night"
                out.append({"file": name, "key": key, "label": label, "when": when})
        return out

    def pending_revert(self, body: Any) -> dict[str, Any]:
        """적용 대기 한 항목만 마지막 실행 때 값으로(같은 파일의 다른 변경은 그대로)."""
        b = _obj(body, {"file", "key"}, {"file", "key"})
        name, key = b["file"], b["key"]
        if name not in overlay.USER_FILES or not isinstance(key, str) or len(key) > 120:
            raise ApiError(422, "없는 항목", "key")
        with self.store.locked():
            base = baseline(self.store, name, self._marks()[name])
            cur = current(self.store, name)
            items = dict(diffs(name, base, cur, self._pending_ctx())) if base is not None else {}
            if key not in items:
                raise ApiError(404, "없는 항목", "key")
            try:
                model = model_for(name).model_validate(revert_key(name, key, base, cur, self._pending_ctx()))
            except (KeyError, ValidationError) as e:
                raise ApiError(422, "되돌릴 수 없는 항목", "key") from e
            if name == "keywords.yaml":
                hid = self._save_keywords(model, f"항목 되돌리기 {key}", items[key] + " · 되돌림")
            elif name == "sources.yaml":
                hid = self._save_sources(model, f"항목 되돌리기 {key}", items[key] + " · 되돌림")
            elif name == "brief.yaml":
                hid = self._save_brief(model, f"항목 되돌리기 {key}", items[key] + " · 되돌림")
            else:
                hid = self.store.write(name, model, f"항목 되돌리기 {key}", items[key] + " · 되돌림")
        return {"history_id": hid}

