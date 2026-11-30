"""지난 발행본에 용어 표기 사전 적용(용어 표기 조합 (d)-5, 2026-11-30, LLM 0원).

발행된 주 현재판 토픽의 최종판(topic_pages 마지막 판)에 사전 치환(인용문·코드·URL 밖, 작성 루프의 코드 정리와 같은 규칙)을 하고
topics.title·summary를 맞춘다. 남은 음차는 사유 기록 origin=term으로 다시 채운다(기존 term 기록은 지우고 새로). 출처 목록 제목·URL·
근거 id는 페이지에 없거나 건너뛰는 칸이라 바뀌지 않는다. 다시 돌리면 바꿀 것이 없어 같은 결과(멱등).
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from ..core import config
from ..core.artifacts_brief import TopicPage
from ..core.db import DB
from . import check_records as cr
from . import term_check
from .aliases import apply_translit, strip_protected, word_patterns
from .checks import _canon_slots, _canon_visuals, _set
from .evidence import week_evidence

_DUP = re.compile(r"(?<![\w.+-])([A-Za-z][\w.+-]*(?: [\w.+-]+)*)\(\1\)")  # checks._canonical_names_and_spacing와 같은 병기 정리


def convert(page: TopicPage, pats: list[tuple[re.Pattern[str], str]]) -> tuple[TopicPage, Counter[str]]:
    """페이지 글자에 사전 치환. (새 페이지, 영문 표기별로 바꾼 횟수)."""
    n: Counter[str] = Counter()

    def fn(text: str) -> str:
        bare = strip_protected(text)
        for pat, en in pats:
            k = len(pat.findall(bare))
            if k:
                n[en] += k
                bare = pat.sub(en, bare)
        return _DUP.sub(r"\1", apply_translit(text, pats))
    page = _canon_visuals(page, fn, [])
    for loc, text in _canon_slots(page):
        if (new := fn(text)) != text:
            page = _set(page, loc, new)
    return page, n


def _evidence_texts(db: DB, week: str, run_id: str, cache: dict[str, Any]) -> dict[str, str]:
    """토픽 → 근거 글(구성원 제목 + 항목 글). 주마다 week_evidence 한 번."""
    if week not in cache:
        cache[week] = week_evidence(db, week).members
    members = cache[week]
    out: dict[str, list[str]] = {}
    for r in db.conn.execute("SELECT DISTINCT topic_id, member FROM topic_evidence WHERE run_id=?", (run_id,)):
        m = members.get(r["member"])
        if m is not None:
            out.setdefault(r["topic_id"], []).append(" ".join([m.title or "", *(it.text for it in m.items)]))
    return {k: " ".join(v) for k, v in out.items()}


def backfill(db: DB, apply: bool = False) -> dict[str, Any]:
    cfg = config.load("brief.yaml")
    pats = word_patterns(cfg.aliases.transliteration)
    rows = db.conn.execute(
        "SELECT t.run_id, t.topic_id, t.week, t.checks_json FROM topics t JOIN weeks w ON w.week=t.week AND w.current_run_id=t.run_id "
        "WHERE w.status='published' AND t.status!='failed' ORDER BY t.week, t.rank").fetchall()
    replaced: Counter[str] = Counter()
    candidates: Counter[tuple[str, str, str]] = Counter()
    remaining, updates, cache, ev_by_run = [], [], {}, {}
    stats: Counter[str] = Counter()
    for r in rows:
        pj = db.conn.execute("SELECT id, page_json FROM topic_pages WHERE run_id=? AND topic_id=? ORDER BY round DESC, id DESC LIMIT 1",
                             (r["run_id"], r["topic_id"])).fetchone()
        if pj is None:
            continue
        stats["topics"] += 1
        page = TopicPage.model_validate_json(pj["page_json"])
        new, n = convert(page, pats)
        replaced.update(n)
        stats["changed_topics"] += new != page
        if r["run_id"] not in ev_by_run:
            ev_by_run[r["run_id"]] = _evidence_texts(db, r["week"], r["run_id"], cache)
        terms = term_check.records(new, ev_by_run[r["run_id"]].get(r["topic_id"], ""), cfg)
        for x in terms:
            ko, en = re.findall(r"'([^']+)'", x["comment"])[:2]
            remaining.append({"topic": r["topic_id"], "loc": x["sub_loc"], "ko": ko, "en": en, "type": x["type"]})
            candidates[(ko, en, x["type"])] += 1
        recs = [x for x in cr.load(r["checks_json"]) if x["origin"] != "term"] + terms
        if new != page or cr.dump(recs) != r["checks_json"]:
            updates.append((pj["id"], new, cr.dump(recs), r["run_id"], r["topic_id"]))
    if apply and updates:
        with db.conn:
            for pid, page, checks_json, run_id, topic_id in updates:
                db.conn.execute("UPDATE topic_pages SET page_json=? WHERE id=?", (page.model_dump_json(), pid))
                db.conn.execute("UPDATE topics SET title=?, summary=?, checks_json=? WHERE run_id=? AND topic_id=?",
                                (page.title, page.summary, checks_json, run_id, topic_id))
    stats["replaced"], stats["remaining"] = sum(replaced.values()), len(remaining)
    return {"stats": dict(stats), "replaced_by_name": dict(replaced.most_common()), "remaining": remaining,
            "candidates": [{"ko": k, "en": e, "type": t, "n": c} for (k, e, t), c in candidates.most_common()],
            "written": len(updates) if apply else 0}
