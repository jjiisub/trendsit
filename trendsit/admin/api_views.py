"""관리 화면(12/1 B단계)의 읽기·미리보기·순서 기준·토픽 수·알림 API. AdminApp이 상속한다. LLM·임베딩 없음.

지난주 = 마지막으로 발행된 주(weeks.status published). 행방은 fate.py, 순서 기준은 brief/rank.py(특징 파일).
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..brief import rank as rk
from ..brief.evidence import week_label
from ..collect.keywords import _pattern
from ..core import config, overlay
from ..core import overlay_more as om
from ..core.db import KST
from ..filter import relevance_v2 as rv2
from . import fate
from .api_common import EXAMPLES, ApiError, _bool, _obj, _text, _validation

CRITERIA = [  # 화면 이름과 보조 글씨
    ["relevance", "관련성", "주제 관련 정도(높음·중간·낮음)"],
    ["sources", "언급한 곳 수", "같은 소식을 다룬 사이트 수"],
    ["articles", "다룬 글 수", "같은 소식의 글 수(같은 매체 포함)"],
    ["interest", "관심사 유사도", "관심사와 가까운 정도"],
    ["recency", "최신성", "가장 최근 글 날짜"],
    ["priority", "소스 우선순위", "소스 화면 설정값"],
]


class ViewsApi:
    # self.store·config_dir·db_path·site_json·today·_db·_keywords·_sources는 AdminApp이 준다

    # ---------- 공통 ----------
    def _week(self, db: Any) -> fate.WeekCtx:
        wk = fate.latest_week(db)
        ctx = fate.week_ctx(db, wk, features_dir=self.store.dir / "rank_features") if wk else None
        if ctx is None:
            raise ApiError(404, "발행된 주가 없음")
        if ctx.feats:  # "지금 순위" = 지금 저장된 정렬 규칙(소스 우선순위 포함)으로 지난주 묶음을 줄 세운 위치. 화면 어디서나 이 값
            self._reprio(ctx)
            ctx.pos = fate.positions(ctx.feats, *self._rule())
        return ctx

    def _rule(self) -> tuple[str, dict[str, int] | None]:
        """운영에 쓰이는 정렬 규칙(mode, weights). 기본 brief.yaml에는 rank가 없어 저장값이 없으면 기본 정렬."""
        ub = self._brief_user()
        if ub.rank and ub.rank.mode == "weighted" and ub.rank.weights:
            return "weighted", ub.rank.weights.model_dump()
        return "lexicographic", None

    def _cut(self) -> int:
        """다음 실행의 편집장 입력 수(설정 select.max_candidates). 앞으로를 미리 보는 곳(정렬 미리보기·글 찾기 추천·키워드 미리보기)의
        "상위 N"은 이 값, 지난주 사실(관리 홈 "상위 20개 검토", 글 행방)은 그 주의 실제 값(ctx.limit)."""
        return int(overlay._base_raw(self.config_dir, "brief.yaml")["select"]["max_candidates"])

    def _when(self) -> dict[str, str]:
        now = datetime.now(KST)
        night = (now + timedelta(days=1 if now.hour >= 2 else 0)).replace(hour=2, minute=0)
        mon = now + timedelta(days=(7 - now.weekday()) % 7)
        if now.weekday() == 0 and now.hour >= 7:
            mon += timedelta(days=7)
        prev = (mon - timedelta(days=7)).isocalendar()
        d = "월화수목금토일"
        return {"nightly": f"{night.month}/{night.day}({d[night.weekday()]}) 02:00",
                "weekly": f"{mon.month}/{mon.day}(월) 07:00",
                "weeklyLabel": week_label(f"{prev.year}-W{prev.week:02d}")[0]}

    def _items(self, db: Any, ctx: fate.WeekCtx) -> list[dict[str, Any]]:
        return self._bundle(db, ctx)[1]

    def _bundle(self, db: Any, ctx: fate.WeekCtx) -> tuple[list[Any], list[dict[str, Any]]]:
        """(그 주 행, 행방). DB 파일이 바뀌지 않았으면 다시 읽지 않는다(화면 한 번에 여러 API가 같은 것을 쓴다)."""
        try:
            st = self.db_path.stat()
            key = (ctx.week, ctx.run_id, tuple(ctx.pos.items()), st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        cache = getattr(self, "_bundle_cache", None)
        if key is not None and cache and cache[0] == key:
            return cache[1]
        rows = fate.week_rows(db, ctx.week)
        val = (rows, fate.items(db, ctx, rows))
        self._bundle_cache = (key, val)
        return val

    def _site_runs(self) -> list[dict[str, Any]]:
        """site.json의 runs. 파일(수정 시각·크기)이 바뀌지 않았으면 다시 파싱하지 않는다(site.json은 빌드가 통째로 다시 씀)."""
        p: Path = self.site_json
        try:
            st = p.stat()
        except OSError:
            return []
        key = (str(p), st.st_mtime_ns, st.st_size)
        cache = getattr(self, "_runs_cache", None)
        if cache and cache[0] == key:
            return list(cache[1])
        try:
            runs = json.loads(p.read_text(encoding="utf-8")).get("runs") or []
        except (json.JSONDecodeError, OSError):
            return []
        self._runs_cache = (key, runs)
        return list(runs)

    def _weekly_runs(self) -> list[dict[str, Any]]:
        out, seen = [], set()
        for r in self._site_runs():
            if r.get("kind") != "weekly" or r.get("status") != "ok" or r.get("label") != "from cluster":
                continue
            t = (r.get("summary") or {}).get("topics")
            if not t or r.get("week") in seen:
                continue
            seen.add(r.get("week"))
            out.append({"id": r["id"], "week": week_label(r["week"])[0], "wid": r["week"], "at": r["at"], "topics": t,
                        "min": round((r.get("duration_sec") or 0) / 60, 1), "usd": r.get("cost_usd") or 0,
                        "parts": self._run_parts(r, t)})
        return out[:7]

    def _run_parts(self, r: dict[str, Any], topics: int) -> dict[str, float] | None:
        """주간 실행 한 번을 단계로 나눔: 편집장(후보 수에 비례), 작성·검수(토픽 수에 비례), 나머지(고정). 초·달러.
        단계 기록이나 그 실행의 후보 수가 없으면 None(그 실행은 토픽당 평균으로만 씀)."""
        steps = [x for x in r.get("steps") or [] if x.get("name") != "weekly 끝"]
        ed = [x for x in steps if x.get("name") == "editor_select"]
        wr = [x for x in steps if str(x.get("name", "")).startswith("writer")]
        if not ed or not wr:
            return None
        n_cand = 0
        with self._db() as db:
            if db is not None:
                row = db.execute("SELECT plan_json FROM briefing_plans WHERE run_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
                n_cand = len(json.loads(row["plan_json"] or "{}").get("decisions") or []) if row else 0
        if not n_cand:
            return None
        sec = lambda xs: sum(x.get("duration_sec") or 0 for x in xs)  # noqa: E731
        usd = lambda xs: sum(x.get("cost_usd") or 0 for x in xs)  # noqa: E731
        rest = [x for x in steps if x not in ed and x not in wr]
        return {"cands": n_cand, "fixed_sec": sec(rest), "fixed_usd": usd(rest), "cand_sec": sec(ed) / n_cand,
                "cand_usd": usd(ed) / n_cand, "topic_sec": sec(wr) / topics, "topic_usd": usd(wr) / topics}

    # ---------- 홈 ----------
    def week_view(self) -> dict[str, Any]:
        with self._db() as db:
            if db is None:
                raise ApiError(503, "DB 없음")
            ctx = self._week(db)
            its = self._items(db, ctx)
            repos = db.execute("SELECT COUNT(*) FROM items WHERE week=? AND channel='github'", (ctx.week,)).fetchone()[0]
        label, rng, _, _ = week_label(ctx.week)
        by_src = Counter(o["s"] for o in its)
        kw, _, effs = self._keywords()
        src = self._sources()
        brief = config.FILES["brief.yaml"].model_validate(overlay.merge(
            "brief.yaml", overlay._base_raw(self.config_dir, "brief.yaml"), self.config_dir, self.store.dir))
        return {"week": {"id": ctx.week, "label": label, "range": rng.replace(" ", ""), "published_at": ctx.published_at,
                         "topics": len({v[0] for v in ctx.topics.values()}), "toEditor": ctx.limit},
                "when": self._when(), "funnel": fate.funnel(its, ctx, repos),
                "by_source": by_src.most_common(),
                "counts": {"keywords": sum(e.enabled for e in effs), "exclude": len(kw.exclude),
                           "sources_on": sum(s.is_enabled for s in [*src.text, *src.video]),
                           "repos": len(src.github.tracked)},
                "topics": {"max": brief.select.topics.max, "mode": brief.select.rank.mode},
                "push": self._notify_state(), "pending": self.pending(), "runs": self._site_runs()[:10]}

    def week_items(self) -> dict[str, Any]:
        with self._db() as db:
            if db is None:
                raise ApiError(503, "DB 없음")
            ctx = self._week(db)
            rows, its = self._bundle(db, ctx)
        kw, flt, _ = self._keywords()
        base_ids = [k["id"] for k in overlay._base_raw(self.config_dir, "keywords.yaml").get("keywords") or []]
        now = self._statuses(kw, flt, rows, base_ids)
        its = [o | {"ks": now.get(o["id"])} for o in its]  # 지금 기준(저장된 내 기준 + 관련성 판정 v2)의 키워드 단계 결과
        titles = {cid: t for cid, (_, t) in ctx.topics.items()}
        return {"week": ctx.week, "items": its, "limit": ctx.limit, "cut": self._cut(), "has_features": bool(ctx.pos),
                "clusters": {str(c): ctx.labels.get(c, "") for c in {o["c"] for o in its if "c" in o}},
                "topics": {str(c): t for c, t in titles.items()}}

    def source_week(self) -> dict[str, Any]:
        """소스별 지난주 건수: 주간 발행 시점까지 들어온 글(n)과 발행 뒤 늦게 온 글(late). 실패하면 빈 dict."""
        try:
            with self._db() as db:
                if db is None:
                    return {}
                ctx = self._week(db)
                its = self._items(db, ctx)
                repo = db.execute("SELECT source_id, COUNT(*) FROM items WHERE week=? AND channel='github' GROUP BY source_id",
                                  (ctx.week,)).fetchall()
        except ApiError:
            return {}
        out: dict[str, Any] = {"week": ctx.week, "by": {}}
        for o in its:
            d = out["by"].setdefault(o["sid"], {"n": 0, "late": 0, "pass": 0})
            if o["f"] == "late":
                d["late"] += 1
            else:
                d["n"] += 1
                d["pass"] += o["f"] not in ("kw", "ex")
        for sid, cnt in repo:
            out["by"].setdefault(sid, {"n": 0, "late": 0, "pass": 0})["n"] += cnt
        return out

    def source_candidates(self) -> dict[str, Any]:
        """추천 소스: config/sources.candidates.yaml(운영 설정 아님) 중 아직 없는 것. 시험 수집에 넣을 주소를 붙인다."""
        p = self.config_dir / "sources.candidates.yaml"
        raw = overlay._base_raw(self.config_dir, "sources.candidates.yaml") if p.exists() else {}
        have = {s.id for s in [*self._sources().text, *self._sources().video]}
        special = {"arxiv": "https://rss.arxiv.org/rss/cs.CL", "hackernews": "https://news.ycombinator.com"}
        out = []
        for c in raw.get("text") or []:
            if c.get("id") in have:
                continue
            out.append({"id": c.get("id"), "name": c.get("name"), "fetch": c.get("fetch"),
                        "url": c.get("feed") or special.get(c.get("fetch") or "")})
        return {"candidates": out}

    # ---------- 키워드: 지난주 건수·일괄 미리보기 ----------
    def keyword_stats(self) -> dict[str, Any]:
        _, _, effs = self._keywords()
        with self._db() as db:
            if db is None:
                raise ApiError(503, "DB 없음")
            ctx = self._week(db)
            rows, its = self._bundle(db, ctx)
        _, flt, _ = self._keywords()
        hit = self._hits(rows, tuple(flt.relevance_v2.strip_patterns) if flt.relevance_v2.enabled else ())
        # 단독 일치 = 이 키워드만 끄면 키워드 단계에서 빠지는 글 수. 미리보기(keyword_batch_preview)와 같은 계산이라
        # 기준 설정의 "단독 일치 n건"·확인 시트 "이 키워드만 일치 n건 제외"·미리보기 "−n건"이 같은 수가 된다
        base_ids = [k["id"] for k in overlay._base_raw(self.config_dir, "keywords.yaml").get("keywords") or []]
        kw0, flt0, _ = self._keywords()
        tab = self._match_table(kw0, flt0, rows, base_ids)
        p0 = {i for i, (t, b, w) in tab.items() if (t or b) and not (not t and w)}
        out = []
        for e in effs:
            mine = [o for o in its if e.id in o["k"]]
            if e.enabled:  # 끄면: 남은 제목 키워드가 없고(제외어가 걸리거나 남은 키워드가 없으면) 빠짐 — _statuses(off=)와 같은 규칙
                only = sum(1 for i in p0 if not (tab[i][0] - {e.id}) and (tab[i][2] or not (tab[i][1] - {e.id})))
            else:
                only = sum(len(o["k"]) == 1 and o["f"] not in ("kw", "ex") for o in mine)
            out.append({"id": e.id, "matched": len(mine),
                        "only": only,
                        "aliasHits": [[a, len(hit(a)[0] | hit(a)[1])] for a in e.aliases]})
        exc = Counter(o["w"] for o in its if o["f"] == "ex")
        return {"week": ctx.week, "keywords": out, "exclude": dict(exc)}

    def _draft_user(self, b: dict[str, Any]) -> overlay.UserKeywords:
        user = self.store.user_keywords().model_copy(deep=True)
        _, _, effs = self._keywords()
        ids = {e.id for e in effs}
        for kid, on in (b.get("keywords") or {}).items():
            if kid not in ids:
                raise ApiError(422, "없는 키워드", f"keywords.{kid}")
            cur = user.keywords.get(kid) or overlay.UserKeyword()
            cur.enabled = _bool(on, f"keywords.{kid}")
            user.keywords[kid] = cur
        from .api_common import _slug

        for i, name in enumerate(b.get("add") or []):
            name = _text(name, f"add[{i}]", 1, 60)
            kid = _slug(name)
            if kid in ids or kid in user.keywords:
                raise ApiError(409, "같은 이름·id의 키워드가 있음", f"add[{i}]")
            user.keywords[kid] = overlay.UserKeyword(name=name)
        ex = user.exclude
        add = list(ex.add) + [_text(w, "exclude_add", 1, 30) for w in b.get("exclude_add") or []]
        rem = list(ex.remove) + [_text(w, "exclude_remove", 1, 30) for w in b.get("exclude_remove") or []]
        restored = {w.casefold() for w in b.get("exclude_restore") or []}
        user.exclude = overlay.ExcludeEdit(add=list(dict.fromkeys(add)),
                                           remove=[w for w in dict.fromkeys(rem) if w.casefold() not in restored])
        return user

    def _statuses(self, kw: Any, flt: Any, rows: list[Any], base_ids: list[str], off: frozenset[str] = frozenset()) -> dict[int, str]:
        """글마다 키워드 단계 결과(pass / no_keyword / excluded:낱말). 운영 필터와 같은 규칙(relevance_v2.keyword_status →
        collect.keywords.KeywordMatcher). 낱말마다 걸리는 글 집합을 한 번만 계산해 두고 조합만 바꾼다(미리보기를 빠르게).
        off: 이 키워드들을 끈 것으로 보고 계산(끈 설정을 다시 만든 것과 같은 결과, 테스트가 확인)."""
        out = {}
        for i, (title, body, word) in self._match_table(kw, flt, rows, base_ids).items():
            t, b = title - off, body - off
            w = None if t else word
            out[i] = f"excluded:{w}" if w else ("pass" if t or b else "no_keyword")
        return out

    def _match_table(self, kw: Any, flt: Any, rows: list[Any], base_ids: list[str]) -> dict[int, tuple[set[str], set[str], str | None]]:
        """글 id → (제목에 걸린 키워드, 제목 말고 본문에만 걸린 키워드, 걸린 첫 제외어)."""
        v2 = flt.relevance_v2
        pats = tuple(v2.strip_patterns) if v2.enabled else ()
        if v2.enabled:
            kw = rv2.keywords_with_aliases(kw, v2.extra_aliases, off=base_ids)
        hit = self._hits(rows, pats)
        rules = [(k.id, [hit(a) for a in k.aliases]) for k in kw.keywords]
        excl = [(w, hit(w)) for w in kw.exclude]
        out = {}
        for r in rows:
            i = r["id"]
            title = {kid for kid, hs in rules if any(i in t for t, _ in hs)}
            body = {kid for kid, hs in rules if kid not in title and any(i in b for _, b in hs)}
            out[i] = (title, body, next((w for w, (t, b) in excl if i in t or i in b), None))
        return out

    def _hits(self, rows: list[Any], pats: tuple[str, ...]) -> Any:
        """낱말 → (제목에 걸린 글 id 집합, 요약·본문 앞부분에 걸린 글 id 집합). 행 묶음이 같으면 다시 계산하지 않는다."""
        key = (id(rows), len(rows), pats)
        cache = getattr(self, "_hit_cache", None)
        if not cache or cache[0] != key:
            from ..collect.keywords import BODY_HEAD

            texts = [(r["id"], r["title"] or "", f"{rv2.strip_boilerplate(r['summary_feed'], pats)}\n"
                      f"{rv2.strip_boilerplate(r['body'], pats)[:BODY_HEAD]}") for r in rows]
            cache = (key, texts, {})
            self._hit_cache = cache
        texts, memo = cache[1], cache[2]

        def hit(word: str) -> tuple[set[int], set[int]]:
            if word not in memo:
                p = _pattern(word)
                memo[word] = ({i for i, t, _ in texts if p.search(t)}, {i for i, _, b in texts if p.search(b)})
            return memo[word]
        return hit

    def _pass_set(self, kw: Any, flt: Any, rows: list[Any], base_ids: list[str]) -> set[int]:
        return {i for i, v in self._statuses(kw, flt, rows, base_ids).items() if v == "pass"}

    def keyword_batch_preview(self, body: Any) -> dict[str, Any]:
        """저장 전 일괄 미리보기: 지난주 글에 지금 기준과 바꾼 기준을 같은 방식으로 적용해 키워드 단계 통과가 어떻게 바뀌나.
        운영 필터와 같은 규칙(relevance_v2 켜짐이면 꼬리 문구 제거 + 보강 별칭). 소급 적용은 하지 않는다(보기만)."""
        b = _obj(body, {"keywords", "add", "exclude_add", "exclude_remove", "exclude_restore"})
        draft = self._draft_user(b)
        try:
            kw1, flt1, _ = overlay.build_keywords(self.config_dir, draft, self.store.managed())
        except ValidationError as e:
            raise _validation(e, "keywords") from e
        kw0, flt0, _ = self._keywords()
        base_ids = [k["id"] for k in overlay._base_raw(self.config_dir, "keywords.yaml").get("keywords") or []]
        with self._db() as db:
            if db is None:
                raise ApiError(503, "DB 없음")
            ctx = self._week(db)
            rows, its_l = self._bundle(db, ctx)
            its = {o["id"]: o for o in its_l}
        p0, p1 = self._pass_set(kw0, flt0, rows, base_ids), self._pass_set(kw1, flt1, rows, base_ids)
        gain, lose = sorted(p1 - p0, reverse=True), sorted(p0 - p1, reverse=True)
        ex = [{"id": i, "t": its[i]["t"], "s": its[i]["s"], "d": its[i]["d"], "gain": i in p1, "f": its[i]["f"]}
              for i in [*gain[:EXAMPLES], *lose[:EXAMPLES]] if i in its]
        crit0 = {k: v.text for k, v in flt0.relevance_v2.interests.items()}
        crit1 = {k: v.text for k, v in flt1.relevance_v2.interests.items()}
        return {"week": ctx.week, "scanned": len(rows), "pass_before": len(p0), "pass_after": len(p1),
                "gain": len(gain), "lose": len(lose),
                "lose_reached_editor": sum(its[i]["f"] in ("pub", "cand") for i in lose if i in its),
                "cut": (cut := self._cut()),
                "lose_in_cut": sum(1 for i in lose if i in its and its[i]["f"] in ("pub", "cand", "rank")
                                   and isinstance(its[i].get("n"), int) and its[i]["n"] <= cut),
                "examples": ex, "definitions_changed": sorted(k for k in set(crit0) | set(crit1)
                                                              if crit0.get(k) != crit1.get(k))}

    def keyword_count(self, name: str | None) -> dict[str, Any]:
        """이름 하나를 낱말로 썼을 때, 지난주 '키워드에 안 걸림' 글 중 걸리는 수(찾아서 조정하기의 키워드 더하기 제안)."""
        name = _text(name or "", "name", 1, 60)
        pat = _pattern(name)
        with self._db() as db:
            if db is None:
                raise ApiError(503, "DB 없음")
            ctx = self._week(db)
            rows, its_l = self._bundle(db, ctx)
            its = {o["id"]: o for o in its_l}
        n = sum(1 for r in rows if its.get(r["id"], {}).get("f") == "kw"
                and pat.search(f"{r['title'] or ''}\n{r['summary_feed'] or ''}\n{(r['body'] or '')[:2000]}"))
        return {"name": name, "count": n}

    # ---------- 순서 기준 ----------
    def _brief_user(self) -> om.UserBrief:
        return overlay.read_user_brief(self.store.dir) or om.UserBrief()

    def rank_view(self) -> dict[str, Any]:
        with self._db() as db:
            if db is None:
                raise ApiError(503, "DB 없음")
            ctx = self._week(db)
        ub = self._brief_user()
        saved = ub.rank.weights.model_dump() if ub.rank and ub.rank.weights else None
        from ..core.config_brief import RankWeightsCfg

        clusters = []
        for i, f in enumerate(rk.order(ctx.feats, "lexicographic", None), 1):
            pub = ctx.topics.get(f.cluster_id)
            clusters.append({"id": f.cluster_id, "now": i, "label": f.label, "topic": pub[1] if pub else None,
                             "pub": pub[0] if pub else None, "f": {k: getattr(f, k) for k in rk.KEYS},
                             "score": f.score, "sim": f.sim, "sites": f.sites, "video": bool(f.channels.get("video"))})
        return {"week": ctx.week, "limit": self._cut(), "week_limit": ctx.limit, "has_features": bool(ctx.feats), "criteria": CRITERIA,
                "mode": ub.rank.mode if ub.rank else "lexicographic",
                "weights": saved or RankWeightsCfg().model_dump(), "clusters": clusters}

    def _reprio(self, ctx: fate.WeekCtx) -> None:
        """소스 우선순위를 지금 저장된 값으로 다시 계산(소스 화면에서 바꾼 것이 다음 발행 전에도 미리보기에 보이게)."""
        src = self._sources()
        prio = {s.name: s.priority for s in [*src.text, *src.video]}
        with self._db() as db:
            if db is not None:
                names = {r["id"]: r["name"] for r in db.execute("SELECT id, name FROM sources")}
                prio |= {names.get(s.id, s.name): s.priority for s in [*src.text, *src.video]}
        for f in ctx.feats:
            f.priority = max((rk.PRIO.get(prio.get(x, "normal"), 0.5) for x in f.sites), default=0.5)

    def _weights(self, v: Any) -> dict[str, int]:
        b = _obj(v, set(rk.KEYS), set(rk.KEYS) - {"articles"})  # articles는 12/2 추가라 없으면 0
        out = {}
        b = {"articles": 0} | b
        for k in rk.KEYS:
            if not isinstance(b[k], int) or isinstance(b[k], bool) or not 0 <= b[k] <= 100:
                raise ApiError(422, "0~100 정수", f"weights.{k}")
            out[k] = b[k]
        if not sum(out.values()):
            raise ApiError(422, "가중치 합이 0", "weights")
        return out

    def rank_preview(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"weights"}, {"weights"})
        w = self._weights(b["weights"])
        with self._db() as db:
            if db is None:
                raise ApiError(503, "DB 없음")
            ctx = self._week(db)
        if not ctx.feats:
            raise ApiError(409, "미리보기 없음")
        now = ctx.pos
        new = {f.cluster_id: i for i, f in enumerate(rk.order(ctx.feats, "weighted", w), 1)}
        cut = self._cut()
        moved = [{"id": c, "now": now[c], "new": new[c]} for c in now if (now[c] <= cut) != (new[c] <= cut)]
        kept = sum(1 for c in ctx.topics if new.get(c, 10**6) <= cut)
        return {"limit": cut, "into": sum(m["new"] <= cut for m in moved), "out": sum(m["now"] <= cut for m in moved),
                "moved": moved, "topics_kept": kept, "topics": len(ctx.topics), "order": [c for c, _ in
                                                                                            sorted(new.items(), key=lambda x: x[1])]}

    def rank_put(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"mode", "weights"}, {"mode"})
        if b["mode"] not in ("lexicographic", "weighted"):
            raise ApiError(422, "lexicographic | weighted", "mode")
        w = self._weights(b["weights"]) if b.get("weights") is not None else None
        with self.store.locked():
            ub = self._brief_user()
            try:
                ub.rank = om.UserRank(mode=b["mode"], weights=om.RankWeights(**w) if w else None)
            except ValidationError as e:
                raise _validation(e, "rank") from e
            hid = self._save_brief(ub, "정렬 기준 " + ("가중치 정렬" if b["mode"] == "weighted" else "기본 정렬"),
                                   "정렬 기준 · " + ("가중치 정렬 " + " · ".join(f"{n} {w[k]}" for k, n, _ in CRITERIA)
                                                    if w else "기본 정렬"))
        return {"history_id": hid}

    def _save_brief(self, ub: om.UserBrief, action: str, label: str | None = None) -> str:
        try:
            config.FILES["brief.yaml"].model_validate(om.merge_brief(overlay._base_raw(self.config_dir, "brief.yaml"), ub))
        except ValidationError as e:
            raise _validation(e, "brief") from e
        return self.store.write("brief.yaml", ub, action, label)

    # ---------- 토픽 수 ----------
    def topics_view(self) -> dict[str, Any]:
        base = overlay._base_raw(self.config_dir, "brief.yaml")["select"]
        ub = self._brief_user()
        cur = min(ub.topics_max, base["max_candidates"]) if ub.topics_max else base["topics"]["max"]
        wr = self._weekly_runs()
        per_min = [x["min"] / x["topics"] for x in wr if x["topics"]]
        per_usd = [x["usd"] / x["topics"] for x in wr if x["topics"]]
        return {"max": cur, "base_max": base["topics"]["max"], "min": max(om.TOPICS_MIN, 1),
                "editor": base["max_candidates"], "hard_max": min(om.TOPICS_HARD_MAX, base["max_candidates"]),
                "model": [x["parts"] for x in wr if x.get("parts")],
                "per_topic": {"min": [min(per_min, default=0), max(per_min, default=0)],
                              "usd": [min(per_usd, default=0), max(per_usd, default=0)]},
                "weekly_runs": wr}

    def topics_put(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"max"}, {"max"})
        v = b["max"]
        base = overlay._base_raw(self.config_dir, "brief.yaml")["select"]
        hi = min(om.TOPICS_HARD_MAX, base["max_candidates"])
        if not isinstance(v, int) or isinstance(v, bool) or not om.TOPICS_MIN <= v <= hi:
            raise ApiError(422, f"{om.TOPICS_MIN}~{hi} 정수", "max")
        with self.store.locked():
            ub = self._brief_user()
            ub.topics_max = None if v == base["topics"]["max"] else v
            hid = self._save_brief(ub, f"토픽 수 {v}", f"토픽 수 · {v}개")
        return {"history_id": hid, "max": v}

    # ---------- 실행 기록 ----------
    def runs_view(self) -> dict[str, Any]:
        runs = [r for r in self._site_runs() if r.get("kind") in ("nightly", "weekly")][:40]
        bad = [r["id"] for r in runs if r.get("status") != "ok"]
        fails: dict[str, list[dict[str, Any]]] = {}
        if bad:
            with self._db() as db:
                if db is not None:
                    q = f"SELECT id, summary_json FROM runs WHERE id IN ({','.join('?' * len(bad))})"
                    for row in db.execute(q, bad):
                        steps = (json.loads(row["summary_json"] or "{}") or {}).get("steps") or []
                        fails[row["id"]] = [{"name": x.get("name"), "error": str(x.get("error") or "")[:220]}
                                            for x in steps if x.get("exit")]
        out = []
        for r in runs:
            x = {k: r.get(k) for k in ("id", "kind", "at", "duration_sec", "cost_usd", "status", "week", "mode", "summary")}
            if r.get("status") != "ok":
                x["fail"] = fails.get(r["id"], [])
            out.append(x)
        return {"runs": out, "weekly": self._weekly_runs(), "when": self._when()}

    # ---------- 알림 ----------
    def _push_store(self) -> Any:
        from ..push.store import Store as PushStore

        return PushStore(self.push_dir)

    def _notify_state(self) -> dict[str, Any]:
        ops = config.FILES["ops.yaml"].model_validate(overlay.merge(
            "ops.yaml", overlay._base_raw(self.config_dir, "ops.yaml"), self.config_dir, self.store.dir))
        try:
            devices = len(self._push_store().list())
        except OSError:
            devices = 0
        return {"on_publish": ops.push.on_publish, "on_nightly_failure": ops.push.on_nightly_failure, "devices": devices}

    def notify_view(self) -> dict[str, Any]:
        from ..push import send as push_send

        try:
            key = push_send.public_key(self.push_dir)
        except Exception:  # noqa: BLE001 - 키가 없으면 등록 단추만 막힌다
            key = None
        from ..push import hooks as push_hooks

        try:  # 미리보기 = 시험 알림 = 가장 최근 발행 주의 실제 알림
            with self._db() as conn:
                pl = push_hooks.latest_brief_payload(conn) if conn is not None else None
        except Exception:  # noqa: BLE001 - 미리보기는 기본 문구로
            pl = None
        preview = {k: pl["notification"][k] for k in ("title", "body")} if pl else None
        return self._notify_state() | {"when": self._when(), "vapid_key": key, "preview": preview}

    def notify_put(self, body: Any) -> dict[str, Any]:
        b = _obj(body, {"on_publish", "on_nightly_failure"})
        if not b:
            raise ApiError(422, "바꿀 칸이 없음", "")
        vals = {k: _bool(v, k) for k, v in b.items()}
        if any(vals.values()) and not self._notify_state()["devices"]:
            raise ApiError(409, "등록 기기 없음", next(k for k, v in vals.items() if v))
        with self.store.locked():
            un = overlay.read_user_notify(self.store.dir) or om.UserNotify()
            for k, v in vals.items():
                setattr(un, k, v)
            names = {"on_publish": "브리핑 도착", "on_nightly_failure": "실행 실패"}
            txt = ", ".join(f"{names[k]} {'사용' if v else '사용 안 함'}" for k, v in vals.items())
            hid = self.store.write("notify.yaml", un, "알림 " + txt, "알림 · " + txt)
        return {"history_id": hid}
