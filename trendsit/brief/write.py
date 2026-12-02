"""작성자(1단) + 코드 검사 + 검수자 + 작성자 수정 루프(S6-1 5.5~5.6). 라운드: 초안(1) → 반려 → 수정(2) → 반려 → 수정(3). 최대 max_rounds, 코드 반려도 셈. 코드 검사가 반려하면 그 라운드는 검수자를 부르지 않는다(LLM 0원). 같은 이슈(하위 위치·유형·수치 값)가 두 라운드(또는 마지막 라운드 뒤) 남으면 사유 기록(check_records)에 남기고 토픽 status=checked. 공개 배지는 최종판 검수에 남은 검수자 사실 지적만(2026-11-30 (b)). writer_revise는 고친 칸만 낸다(지적 안 된 위치를 바꾸면 되돌리고 횟수를 셈). 잘림(D-42): run_role이 1회 재시도 뒤에도 잘리면 같은 입력에 no_visuals=true로 1회 더(최대 호출 4회, C-5). 대체: writer 실패 → 토픽 제외(failed) / critic 실패(30초 뒤 1회 재시도까지) → summary check=true+attention(5.15-2) / revise 실패 → 이전 판 유지"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any

from ..core.artifacts_brief import (
    AliasLine,
    CriticInput,
    IndexedIssue,
    PlanBrief,
    PreviousTopic,
    Relation,
    ReviewVerdict,
    TopicPage,
    TopicPageNoFigures,
    WriterInput,
    WriterLimits,
    WriterReviseInput,
    loc_lines,
)
from ..core.config_brief import BriefConfig
from ..core.context import Ctx
from ..core.db import DB
from ..core.errors import LLMError
from ..core.role import RoleFailed, load_role, run_role
from . import check_records as cr
from . import checks, figures, fulltext, slides, term_check
from .aliases import AliasTable, dict_pairs, english_target, translit_pattern, word_patterns
from .evidence import EvidenceItem, Member, cap_pack, evidence_docs, pack_index
from .revision import LOC, apply_revision, normalize_loc, top_loc
from .select import Applied


@dataclass
class RoundLog:
    round: int
    checker: str  # code / critic
    status: str  # pass / reject
    issues: list[dict[str, Any]]
    autofix: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    step_id: int | None = None
    reverts: int = 0
    fact_support: dict[str, int] | None = None


@dataclass
class TopicResult:
    topic: Applied
    status: str  # passed / checked / failed
    page: TopicPage | None
    pages: list[tuple[int, TopicPage, dict[str, Any] | None, int | None]]
    rounds: list[RoundLog]
    evidence_ids: list[str]
    dropped_ids: list[str]
    n_sources: int
    attention: list[str] = field(default_factory=list)
    final_round: int = 0
    costs: dict[str, float] = field(default_factory=dict)
    member_by_id: dict[str, str] = field(default_factory=dict)
    checks: list[dict[str, Any]] = field(default_factory=list)  # 배지 사유 기록(check_records, topics.checks_json)
    records: list[dict[str, Any]] = field(default_factory=list)  # 작성 중 쌓는 기록(마지막에 정리해 checks로)
    dropped_diagrams: list[dict[str, Any]] = field(default_factory=list)  # 코드가 visual을 none으로 되돌린 절
    dropped_figures: list[dict[str, Any]] = field(default_factory=list)  # 검사로 버린 figures(V1~V5)·핵심 수치 줄(T1~T3)
    no_visuals: bool = False  # D-42: 잘림 뒤 no_visuals=true로 재시도해 회복한 토픽


# ---------- 입력 조립 ----------
def previous_topic(db: DB, topic_id: str | None) -> PreviousTopic | None:
    if not topic_id:
        return None
    r = db.conn.execute("SELECT t.topic_id, t.title, t.summary, p.page_json FROM topics t JOIN weeks w ON w.week=t.week AND w.current_run_id=t.run_id LEFT JOIN topic_pages p ON p.run_id=t.run_id AND p.topic_id=t.topic_id AND p.round=t.final_round WHERE t.topic_id=?", (topic_id,)).fetchone()
    if r is None:
        return None
    heads = [s["heading"] for s in json.loads(r["page_json"]).get("sections", [])] if r["page_json"] else []
    return PreviousTopic(topic_id=r["topic_id"], title=r["title"] or "", summary=r["summary"] or "", headings=heads)


def writer_limits(cfg: BriefConfig, n_sources: int) -> WriterLimits:
    w = cfg.write
    return WriterLimits(sections=w.sections_for(n_sources), paragraphs_per_section=w.paragraphs.per_section,
                        paragraph_sentences_max=w.paragraphs.sentences_max, paragraph_chars_max=w.paragraphs.chars_max,
                        summary_sentences=w.summary.sentences, summary_chars_max=w.summary.chars_max, heading_chars_max=w.heading_chars_max,
                        head_tiles_max=w.head_tiles_max, tiles_per_section=w.tiles_per_section, visuals_max=w.visuals_max, bars_items=w.bars_items,
                        visuals_target=w.visuals_target, highlights_page=w.highlights.page,
                        table_rows=w.table.rows, table_cols=w.table.cols, slides_max=w.slides_max, video_secs_max=w.video_secs_max,
                        max_refs_per_paragraph=cfg.evidence.max_refs_per_paragraph,
                        figures_max=w.figures.page_max)


def alias_lines(table: AliasTable, members: list[Member], translit: dict[str, str] | None = None) -> list[AliasLine]:
    """정본 ← 별칭. translit을 주면 근거 글에 나온 사전 음차도 '영문 ← 한글' 쌍으로(용어 표기 (d)-3)."""
    names = {n for m in members for n in m.entities}
    by: dict[str, list[str]] = {}
    for r in table.rows:
        if r.status == "approved" and r.keyword_id is None and (r.alias in names or r.canonical in names):
            by.setdefault(r.canonical, []).append(r.alias)
    for en, kos in dict_pairs(" ".join(f"{m.title} {it.text}" for m in members for it in m.items), translit or {}).items():
        by[en] = list(dict.fromkeys([*by.get(en, []), *kos]))
    return [AliasLine(canonical=c, aliases=sorted(a)) for c, a in sorted(by.items())]


def topic_slide_info(ms: list[Member], used_members: set[str], cfg: BriefConfig) -> tuple[list[str], set[int]]:
    """이 토픽 근거에 실제로 쓰인 영상 구성원에서 slide_candidates와 허용 video_secs(타임라인 sec)를 모은다. slides_max로
    자르지 않는다 — 호출부가 cap_pack 뒤 pack 필터까지 거친 다음에 자른다(006-C1-21: 먼저 자르면 자격 있는 다음 후보를 놓친다)."""
    cands: list[str] = []
    secs: set[int] = set()
    for m in ms:
        if m.channel != "video" or m.key not in used_members:
            continue
        cands += m.slide_candidates
        secs |= {t["sec"] for t in m.timeline}
    return cands, secs


def refs_of(page: TopicPage) -> list[str]:
    order = ("point", "number", "event", "context")
    slots = sorted(checks.page_refs(page), key=lambda s: order.index(s.field))
    return list(dict.fromkeys(r for s in slots for r in s.refs))


# ---------- 루프 ----------
def _call(role: Any, inp: Any, ctx: Ctx, costs: dict[str, float], key: str) -> tuple[Any | None, str | None, int | None]:
    before = ctx.budget.session_cost
    try:
        out, err = run_role(role, inp, ctx), None
    except (RoleFailed, LLMError) as e:
        out, err = None, f"{type(e).__name__}: {e}"[:300]
    costs[key] = round(costs.get(key, 0) + ctx.budget.session_cost - before, 6)
    return out, err, ctx.last_step_id


def _canon_translit(table: AliasTable, ms: list[Member], cfg: BriefConfig) -> tuple[dict[str, str], list[tuple[re.Pattern[str], str]]]:
    tl = cfg.aliases.transliteration
    translit = []
    for name in sorted({n for m in ms for n in m.entities if n.strip()}):
        target = english_target(table.canonical(name), tl)  # 다 못 바꾸면(반쪽 'Claude 코드') 이름 패턴 없음, 낱말 단위만
        if target and (pat := translit_pattern(target, tl)) is not None:
            translit.append((pat, target))
    translit += word_patterns(tl)  # 이름 패턴 뒤에 낱말 단위(v1.3)
    return {a: c.canonical for c in alias_lines(table, ms) for a in c.aliases}, translit


def _run_critic(ctx: Ctx, res: TopicResult, topic: Applied, winp: WriterInput, pack: dict[str, list[EvidenceItem]],
                pg: TopicPage, rnd: int, warns: list[str]) -> tuple[Any, str | None, int | None]:
    raw_ids = [e for e in pack if not all(it.kind in ("summary", "context") for it in pack[e])]
    order = [e for e in refs_of(pg) if e in raw_ids] + [e for e in raw_ids if e not in refs_of(pg)]
    evid = fulltext.critic_documents(ctx.db, order, pack)
    cinp = CriticInput(loc_lines=loc_lines(pg), page=pg, evidence=evid, angle=topic.angle, previous=winp.previous, code_warnings=warns, round=rnd)
    critic = load_role("critic", ctx.models)
    out = _call(critic, cinp, ctx, res.costs, "critic")
    if out[0] is None and out[1] and out[1].startswith("LLMError"):  # 5.15-2: 429 등은 30초 뒤 1회 재시도
        time.sleep(30)
        out = _call(critic, cinp, ctx, res.costs, "critic")
    if out[0] is not None and not out[0].atoms and pg.sections:
        res.attention.append("검수자가 원자 사실 0개로 판정(대조 건너뜀), 다시 부름")
        again = cinp.model_copy(update={"code_warnings": [*warns, "직전 판정이 원자 사실 0개: 모든 문장을 원자 사실로 나눠 대조"]})
        out = _call(critic, again, ctx, res.costs, "critic")
        if out[0] is not None and not out[0].atoms:
            out = (None, "원자 사실 0개 판정 반복", out[2])
    return out


def _critic_log(rnd: int, v: ReviewVerdict, step_id: int | None) -> RoundLog:
    return RoundLog(rnd, "critic", v.status, [i.model_dump() for i in v.issues], step_id=step_id, fact_support=v.fact_support.model_dump())


def _live_issues(issues: list[Any], seen: dict[tuple[str, str, str], int], check_locs: set[str], repeat: int,
                 records: list[dict[str, Any]] | None = None, origin: str = "code") -> list[Any]:
    """같은 이슈가 repeat번 남으면 확정(수정에 다시 보내지 않음). 키는 (하위 위치, 유형, 수치 값)(2026-11-30 (b)-3: 절·유형만으로
    묶으면 같은 절의 다른 지적까지 확정됐다)."""
    for key in dict.fromkeys(cr.repeat_key(it) for it in issues):
        seen[key] = seen.get(key, 0) + 1
    live = []
    for it in issues:
        if seen[cr.repeat_key(it)] >= repeat:
            check_locs.add(top_loc(it.loc))
            if records is not None:
                records.append(cr.from_issue(it, origin))
        else:
            live.append(it)
    return live


def _loc_refs(page: TopicPage, loc: str) -> list[str]:
    m = LOC.match(loc)
    if not m or m.group(1):
        return refs_of(page)
    return [r for slot in checks.page_refs(page) if top_loc(slot.loc) == top_loc(loc) for r in slot.refs]


def _revise(ctx: Ctx, res: TopicResult, reviser: Any, aliases: list[AliasLine], page: TopicPage, live: list[Any],
            flagged: set[str], pack: dict[str, list[EvidenceItem]]) -> tuple[TopicPage, dict[str, Any], int | None] | None:
    ids = {x.evidence_id for x in live} | {r for loc in flagged for r in _loc_refs(page, loc)}
    rinp = WriterReviseInput(loc_lines=loc_lines(page), previous=page, issues=[IndexedIssue(idx=i, **x.model_dump()) for i, x in enumerate(live)],
                             evidence=evidence_docs({k: v for k, v in pack.items() if k in ids}), aliases=aliases)
    rev, err, rsid = _call(reviser, rinp, ctx, res.costs, "writer_revise")
    if rev is None:
        res.attention.append(f"수정 실패: {err}")
        return None
    new, reverts, notes = apply_revision(page, rev, flagged)
    res.rounds[-1].reverts = reverts
    res.attention += notes[:3]
    return new, rev.model_dump(), rsid


def _rounds(ctx: Ctx, res: TopicResult, topic: Applied, winp: WriterInput, pack: dict[str, list[EvidenceItem]],
            cfg: BriefConfig, fixers: tuple[Any, Any], slide_candidates: list[str], timeline_secs: set[int],
            page: TopicPage, sid: int | None, review: bool) -> tuple[TopicPage, set[str], dict[str, str]]:
    seen: dict[tuple[str, str, str], int] = {}
    check_locs: set[str] = set()
    last_issue: dict[str, str] = {}
    reviser = load_role("writer_revise", ctx.models)
    raw_page: dict[str, Any] | None = page.raw_dump()
    canon, translit = fixers
    for rnd in range(1, cfg.review.max_rounds + 1):
        chk = checks.run_checks(page, pack, res.n_sources, cfg, canon=canon, slide_candidates=slide_candidates, timeline_secs=timeline_secs, translit=translit, after_revise=rnd > 1)
        page = chk.page
        res.pages.append((rnd, page, raw_page, sid))
        issues = chk.issues + term_check.issues(page, pack, cfg)  # 남은 음차는 근거에 영문 표기가 있을 때만 수정 이슈(용어 표기 (d)-4)
        log = RoundLog(rnd, "code", "reject" if issues else "pass", [i.model_dump() for i in issues], chk.autofix, chk.warnings, sid)
        if not issues and review:
            res.rounds.append(log)
            verdict, err, vsid = _run_critic(ctx, res, topic, winp, pack, page, rnd, chk.warnings)
            if verdict is None:  # 5.15-2: 재시도까지 실패하면 검수 없이 통과시키지 않고 summary check=true(⚠)
                _critic_failed(res, err, check_locs)
                res.rounds.append(RoundLog(rnd, "critic", "reject", [], step_id=vsid))
                res.page, res.final_round = page, rnd
                break
            log = _critic_log(rnd, verdict, vsid)
            issues = verdict.issues if verdict.status == "reject" else []
        res.rounds.append(log)
        if not issues:
            res.status, res.page, res.final_round = "passed", page, rnd
            break
        issues = [i.model_copy(update={"loc": normalize_loc(page, i.loc)}) for i in issues]
        last_issue |= {top_loc(it.loc): f"{log.checker} {it.type}: {it.comment}" for it in issues}
        live = _live_issues(issues, seen, check_locs, cfg.review.same_issue_repeat_to_check, res.records, log.checker)
        flagged = {top_loc(i.loc) for i in live}
        n_secs = len(page.sections)
        revised = None if rnd == cfg.review.max_rounds or not live else _revise(ctx, res, reviser, winp.aliases, page, live, flagged, pack)
        if revised is None:
            check_locs |= flagged
            res.records += [cr.from_issue(it, log.checker) for it in live]
            res.final_round = rnd
            break
        page, raw_page, sid = revised
        if len(page.sections) != n_secs:  # 006-A1-22: add/delete로 번호가 밀리면 옛 sections[i] 기록을 못 믿음
            seen = {k: v for k, v in seen.items() if not k[0].startswith("sections[")}
            check_locs -= {c for c in check_locs if c.startswith("sections[")}
            res.records = [r for r in res.records if not r["loc"].startswith("sections[")]
    else:
        res.final_round = cfg.review.max_rounds
    return page, check_locs, last_issue


def _critic_unseen_pages(ctx: Ctx, res: TopicResult, topic: Applied, winp: WriterInput, pack: dict[str, list[EvidenceItem]],
                         final: TopicPage, check_locs: set[str], cfg: BriefConfig) -> None:
    rnd = res.final_round or cfg.review.max_rounds
    verdict, err, vsid = _run_critic(ctx, res, topic, winp, pack, final, rnd, [])
    if verdict is None:  # A1-3/A2-2/A3-1: 코드 반려만 거친 토픽도 검수 실패는 summary check=true+attention
        return _critic_failed(res, err, check_locs)
    res.rounds.append(_critic_log(rnd, verdict, vsid))
    if verdict.status == "reject":
        issues = [i.model_copy(update={"loc": normalize_loc(final, i.loc)}) for i in verdict.issues]
        check_locs |= {top_loc(i.loc) for i in issues}
        res.records += [cr.from_issue(i, "critic") for i in issues]


def _critic_failed(res: TopicResult, err: str | None, check_locs: set[str]) -> None:
    fulltext.mark_critic_failure(res.attention, err, check_locs)
    res.records.append(cr.record("summary", "critic_fail", None, f"검수 실패: {err}"))


def _drop_code_bad_sections(res: TopicResult, final: TopicPage, pack: dict[str, list[EvidenceItem]], cfg: BriefConfig,
                            last_issue: dict[str, str], check_locs: set[str]) -> tuple[TopicPage, set[int]]:
    """형식·수치 오류가 남은 절은 visual만 비우고(단락은 둠), 근거와 다른 머리 타일은 빼고, 페이지 상한(visuals_max·slides_max) 초과는 뒤에서부터 줄인다(C-2·C-3. head_tiles_max는 figures.screen이 막음)."""
    issues = checks.check(final, pack, res.n_sources, cfg)
    bad_secs = {int(m.group(1)) for i in issues
               if (m := re.match(r"^sections\[(\d+)\]", i.loc)) and ".paragraphs" not in i.loc and ".heading" not in i.loc}
    bad_tiles = {int(m.group(1)) for i in issues if i.type in ("number_mismatch", "wrong_ref") if (m := re.match(r"^head_tiles\[(\d+)\]$", i.loc))}
    bad_tiles |= {int(m.group(1)) for loc in check_locs if (m := re.match(r"^head_tiles\[(\d+)\]$", loc))}  # 007-A1-4/A2-6: 검수자가 지적한 머리 타일도 뺌(⚠ 없이 발행 방지)
    secs = list(final.sections)
    for idx in bad_secs:
        loc = f"sections[{idx}]"
        res.dropped_diagrams.append({"section": loc, "heading": secs[idx].heading, "issue": last_issue.get(loc, "")})
        check_locs.add(loc)
        res.records.append(cr.record(loc, "visual_dropped", None, last_issue.get(loc, ""), still_present=False))
        secs[idx] = secs[idx].model_copy(update={"visual": "none", "bars": None, "table": None, "tiles": [], "events": None, "slide": None, "slide_caption": ""})
    if bad_secs:
        res.attention.append(f"형식·수치 오류가 남은 시각 요소 {len(bad_secs)}개 뺌(절 단락은 유지)")
    w = cfg.write  # 페이지 상한(visuals_max·slides_max) 초과는 뒤에서부터 줄임(C-3, head_tiles_max는 figures.screen이 막음)
    visual_idx = [i for i, s in enumerate(secs) if s.visual != "none"]
    for i in visual_idx[w.visuals_max:]:
        secs[i] = secs[i].model_copy(update={"visual": "none", "bars": None, "table": None, "tiles": [], "events": None})
        check_locs.add(f"sections[{i}]")
        res.records.append(cr.record(f"sections[{i}]", "limit", None, "페이지 시각 요소 상한 초과로 뺌", still_present=False))
    slide_idx = [i for i, s in enumerate(secs) if s.slide]
    for i in slide_idx[w.slides_max:]:
        secs[i] = secs[i].model_copy(update={"slide": None, "slide_caption": ""})
        check_locs.add(f"sections[{i}]")
        res.records.append(cr.record(f"sections[{i}]", "limit", None, "페이지 슬라이드 상한 초과로 뺌", still_present=False))
    n_excess = max(0, len(visual_idx) - w.visuals_max) + max(0, len(slide_idx) - w.slides_max)
    if n_excess:
        res.attention.append(f"페이지 상한 초과로 시각 요소 {n_excess}개 뺌")
    tiles = [t for i, t in enumerate(final.head_tiles) if i not in bad_tiles]
    if bad_tiles:
        res.attention.append(f"근거와 다른 머리 타일 {len(bad_tiles)}개 뺌")
        res.records += [cr.record(f"head_tiles[{i}]", "visual_dropped", None, "머리 타일 뺌", still_present=False) for i in sorted(bad_tiles)]
    return final.model_copy(update={"sections": secs, "head_tiles": tiles}), bad_secs


def _scrub_pack_refs(res: TopicResult, final: TopicPage, pack: dict[str, list[EvidenceItem]]) -> tuple[TopicPage, set[str], dict[int, int]]:
    """저장 직전 안전망(C-1): 남은 pack 밖 refs를 지운다(가짜 출처보다 빈 칸이 낫다). 빈 refs가 되는 단락은 단락째 빼고(절이 통째로 비면 절째), 표·타일·막대도 비면 시각 요소째 뺀다(export C-2의 refs=[] 전체 중단 방지, 006-A2-3). 절을 빼면 뒤 절 번호가 당겨지므로 old→new 번호 대응표도 함께 돌려준다(006-A3-10)."""
    secs, touched, dropped, remap = [], set(), 0, {}
    for i, s in enumerate(final.sections):
        upd: dict[str, Any] = {}
        paras = [p.model_copy(update={"refs": kept}) if (kept := [r for r in p.refs if r in pack]) != p.refs else p for p in s.paragraphs]
        paras = [p for p in paras if p.refs]
        if not paras:
            dropped += 1
            continue
        if paras != list(s.paragraphs):
            upd["paragraphs"] = paras
        if s.tiles:
            tiles2 = [t for t in s.tiles if all(r in pack for r in t.refs)]
            if tiles2 != list(s.tiles):
                upd["tiles"] = tiles2
                if len(tiles2) < 2:
                    upd["visual"], upd["tiles"] = "none", []
        if s.table is not None and (kept := [r for r in s.table.refs if r in pack]) != s.table.refs:
            upd["table"] = s.table.model_copy(update={"refs": kept}) if kept else None
            upd["visual"] = s.visual if kept else "none"
        if s.bars is not None and any(it.ref not in pack for it in s.bars.items):
            upd["visual"], upd["bars"] = "none", None
        if s.events is not None:
            items = [it for it in s.events.items if it.ref is None or it.ref in pack]
            if len(items) != len(s.events.items):
                upd["visual"], upd["events"] = ("none", None) if len(items) < 2 else (s.visual, s.events.model_copy(update={"items": items}))
        if s.slide and s.slide not in pack:
            upd["slide"], upd["slide_caption"] = None, ""
        remap[i] = len(secs)
        if upd:
            s = s.model_copy(update=upd)
            touched.add(f"sections[{remap[i]}]")
        secs.append(s)
    tiles = [t for t in final.head_tiles if all(r in pack for r in t.refs)]
    if touched or dropped or len(tiles) != len(final.head_tiles):
        msg = "pack 밖 근거 id를 최종판에서 지움(C-1)"
        res.attention.append(f"{msg}, 근거 없는 절 {dropped}개 뺌" if dropped else msg)
        return final.model_copy(update={"sections": secs, "head_tiles": tiles}), touched, remap
    return final, touched, remap


def _finalize_page(res: TopicResult, final: TopicPage, pack: dict[str, list[EvidenceItem]], cfg: BriefConfig, last_issue: dict[str, str],
                   check_locs: set[str], ms: list[Member], slide_candidates: list[str], timeline_secs: set[int]) -> tuple[TopicPage, set[str]]:
    """저장 전 마지막 손질: 코드 확인 오류가 남은 시각 요소 빼기 → 미배치 슬라이드 배치 → 프레임 생성 → pack 밖 refs 제거."""
    final, bad_secs = _drop_code_bad_sections(res, final, pack, cfg, last_issue, check_locs)
    final = slides.place_unassigned(final, slide_candidates, timeline_secs, cfg.write.slides_max, exclude=bad_secs)
    final = slides.render_frames(final, {m.key: m for m in ms}, res.attention)
    final, scrubbed_locs, remap = _scrub_pack_refs(res, final, pack)
    res.records = cr.remap(res.records, remap) + [cr.record(loc, "scrub", None, "pack 밖 근거 id를 지움", still_present=False)
                                                  for loc in sorted(scrubbed_locs)]
    # 006-A3-10: 절이 통째로 빠지면 뒤 절의 번호가 당겨진다. sections[old] 위치를 새 번호로 옮기고, 빠진 절을 가리키던 위치는 버린다(그 절 자체가 더는 없음)
    remapped = set()
    for loc in check_locs:
        m = re.match(r"^sections\[(\d+)\]$", loc)
        if not m:
            remapped.add("summary" if loc == "sections" else loc)  # 007-A1-4/A2-6: 페이지 상한(bare "sections") 이슈는 summary ⚠로
        elif (new_i := remap.get(int(m.group(1)))) is not None:
            remapped.add(f"sections[{new_i}]")
    return final, remapped | scrubbed_locs


def _writer_call_count(ctx: Ctx, before_sid: int) -> int:
    """006-C1-1: 이번 토픽의 writer LLM 호출 수(role.py 내부 스키마 재시도 포함)를 센다. 전역 step id 차이는 쓰지 않는다 —
    _log_topic·editor_select 같은 code/다른 역할 step이 사이에 끼면 id가 그만큼 더 벌어져 실제 호출 수보다 많게 보인다(전역 autoincrement)."""
    row = ctx.db.conn.execute("SELECT COUNT(*) AS n FROM steps WHERE run_id=? AND role='writer' AND kind='llm' AND id>?",
                             (ctx.tracer.run_id, before_sid)).fetchone()  # type: ignore[union-attr]
    return row["n"]


def _writer_role(ctx: Ctx, winp: WriterInput) -> Any:
    """작성자 역할. 그림 상한 0이면 figures 칸을 뺀 출력 스키마로(2026-12-02 그림 끔: 모델이 그 칸에 토큰을 쓰지 않게)."""
    role = load_role("writer", ctx.models)
    return replace(role, output_cls=TopicPageNoFigures) if winp.limits.figures_max == 0 else role


def _initial_page(ctx: Ctx, winp: WriterInput, res: TopicResult, draft: TopicPage | None) -> tuple[TopicPage | None, str | None, int | None, WriterInput]:
    """초안을 부르거나(draft 주면 그대로) 잘림이면 no_visuals로 1회 더(D-42·C-5, winp도 갈아 끼워 돌려줌)."""
    if draft is not None:
        draft = draft.model_copy(update={"sections": [s.model_copy(update={"check": False}) for s in draft.sections]})
        return draft, None, None, winp
    before_sid = ctx.last_step_id or 0
    page, err, sid = _call(_writer_role(ctx, winp), winp, ctx, res.costs, "writer")
    used = _writer_call_count(ctx, before_sid)  # 이번 토픽이 쓴 writer LLM 호출 수(스키마 재시도 포함)
    if page is None and err and "출력 잘림" in err and used <= 2:  # D-42·C-5: 기본 호출이 2회 안이었을 때만 no_visuals 1회 더
        res.attention.append("작성 잘림, no_visuals로 재시도")
        res.no_visuals = True  # 시도했음을 바로 기록(detail.no_visuals, 성공 여부와 무관)
        winp2 = winp.model_copy(update={"no_visuals": True})
        page, err2, sid = _call(_writer_role(ctx, winp2), winp2, ctx, res.costs, "writer")
        # v1.2 C-5: 상한은 토픽당 최대 5회(기본 ≤2 + no_visuals 쪽 run_role 1회 ≤3)이고, 성공한 판은 횟수 때문에 버리지 않는다
        if page is not None:
            winp = winp2
        err = err2 if page is None else err
    return page, err, sid, winp


def write_topic(ctx: Ctx, topic: Applied, members: dict[str, Member], table: AliasTable, cfg: BriefConfig,
               review: bool = True, draft: TopicPage | None = None) -> TopicResult:
    """draft를 주면 작성자를 부르지 않고 그 초안부터 검사·검수(--from-step review)."""
    ms = [members[k] for k in topic.members if k in members]
    kept, dropped = cap_pack(ms, cfg.evidence.max_tokens_per_topic)
    pack = pack_index(kept)
    n_sources = len({it.member for it in kept})
    res = TopicResult(topic, "failed", None, [], [], list(pack), dropped, n_sources, costs={}, member_by_id={i: v[0].member for i, v in pack.items()})
    if not pack:
        res.attention.append("근거 없음")
        return res
    used_members = {it.member for v in pack.values() for it in v}
    for m in ms:
        if m.corrections.get("_no_text") and m.key in used_members:
            res.attention.append(f"원문 없음: {m.key}")
    slide_candidates, timeline_secs = topic_slide_info(ms, used_members, cfg)
    slide_candidates = [c for c in slide_candidates if c in pack][: cfg.write.slides_max]  # 006-A2-9·006-C1-21: 필터 먼저, 자르기는 그 뒤
    winp = WriterInput(plan=PlanBrief(rank=topic.rank, angle=topic.angle, relation=Relation(type=topic.relation_type, topic_id=topic.relation_topic_id)),
                       evidence=evidence_docs(pack), previous=previous_topic(ctx.db, topic.relation_topic_id), aliases=alias_lines(table, ms, cfg.aliases.transliteration),
                       limits=writer_limits(cfg, n_sources), slide_candidates=slide_candidates, no_visuals=False)
    page, err, sid, winp = _initial_page(ctx, winp, res, draft)
    if page is None or not page.sections:
        # pipeline._log_topic이 토픽마다 steps(writer,code) 행을 하나 남긴다(D-37 counts.written). 여기서 또
        # 남기면 실패 토픽이 두 번 세이므로(006-A1-24) attention에만 적고 트레이스는 _log_topic에 맡긴다
        msg = "작성 실패: 잘림" if err and "출력 잘림" in err else f"작성 실패: {err or '절 없음'}"
        res.attention.append(msg)
        return res
    page, check_locs, last_issue = _rounds(ctx, res, topic, winp, pack, cfg, _canon_translit(table, ms, cfg),
                                           slide_candidates, timeline_secs, page, sid, review)
    final = res.page or page
    if review and not any(lg.checker == "critic" for lg in res.rounds) and res.status != "passed":
        _critic_unseen_pages(ctx, res, topic, winp, pack, final, check_locs, cfg)
    _settle_critic(res, final)
    final, check_locs = _finalize_page(res, final, pack, cfg, last_issue, check_locs, ms, slide_candidates, timeline_secs)
    if not final.sections:  # 근거 정리로 절이 모두 비면 격리(토픽 단위, export C-2 전체 중단 방지)
        res.status, res.page, res.attention = "failed", None, res.attention + ["근거 정리 뒤 남은 절 없음, 작성 실패"]
        return res
    final = final.model_copy(update={"glance": []})  # 새 글에는 '한눈에' 칸이 없다(옛 데이터 호환으로 스키마에만 남음)
    final, res.dropped_figures = figures.screen(final, 0 if winp.no_visuals else winp.limits.figures_max, winp.limits.head_tiles_max, pack)
    res.checks = _settle_code(res.records, checks.check(final, pack, res.n_sources, cfg), final)
    marks, _failed = cr.public_marks(res.checks, final)  # 절 check = 그 절에 공개 표시가 있음(2026-11-30 (b))
    secs = [s.model_copy(update={"check": any(m.startswith(f"sections[{i}].") for m in marks)}) for i, s in enumerate(final.sections)]
    final = final.model_copy(update={"sections": secs})
    if check_locs or any(r["still_present"] for r in res.checks) or res.status != "passed":
        res.status = "checked"
    res.checks += term_check.records(final, term_check.evidence_text(pack), cfg)  # 관리 화면 '표기 확인'만(상태·공개 배지와 무관)
    res.page = final
    if res.pages and res.pages[-1][1] != final:
        res.pages.append((res.final_round, final, None, None))
    return res


def _settle_critic(res: TopicResult, page: TopicPage) -> None:
    """검수자 기록의 still_present: 마지막 검수 판정이 같은 위치·유형을 다시 지적했는가(검수 통과 뒤면 모두 해소)."""
    last = next((lg for lg in reversed(res.rounds) if lg.checker == "critic"), None)
    left = [i | {"loc": normalize_loc(page, i["loc"])} for i in last.issues] if last and last.status == "reject" else []
    res.records = [r | {"still_present": cr.same_issue(r, left)} if r["origin"] == "critic" else r for r in res.records]


def _settle_code(records: list[dict[str, Any]], final_issues: list[Any], page: TopicPage) -> list[dict[str, Any]]:
    """코드 기록의 still_present = 최종판 코드 재검사에 남았는가. 같은 (위치, 유형, 사유)는 하나로, 지운 대상은 해제."""
    out = {}
    for r in records:
        if r["origin"] == "code":
            r = r | {"still_present": cr.same_issue(r, final_issues)}
        out[(r["loc"], r.get("sub_loc"), r["origin"], r.get("type"), r.get("comment"))] = r
    return cr.settle(list(out.values()), page)


# ---------- 저장 ----------
def save(db: DB, res: TopicResult, run_id: str) -> None:
    t = res.topic
    with db.conn:
        seen_rounds = set()
        for rnd, page, raw, step_id in res.pages:
            if rnd in seen_rounds:
                db.conn.execute("UPDATE topic_pages SET page_json=? WHERE run_id=? AND topic_id=? AND round=?",
                                (page.model_dump_json(), run_id, t.topic_id, rnd))
                continue
            seen_rounds.add(rnd)
            db.conn.execute("INSERT INTO topic_pages(run_id, topic_id, round, page_json, raw_json, step_id) VALUES (?,?,?,?,?,?)",
                            (run_id, t.topic_id, rnd, page.model_dump_json(), json.dumps(raw, ensure_ascii=False) if raw else None, step_id))
        for lg in res.rounds:
            db.conn.execute(
                "INSERT INTO verdicts(run_id, topic_id, round, checker, status, issues_json, autofix_json, step_id) VALUES (?,?,?,?,?,?,?,?)",
                (run_id, t.topic_id, lg.round, lg.checker, lg.status, json.dumps(lg.issues, ensure_ascii=False),
                 json.dumps({"autofix": lg.autofix, "warnings": lg.warnings, "reverts": lg.reverts, "fact_support": lg.fact_support}, ensure_ascii=False), lg.step_id))
        page = res.page
        if page is not None and res.status != "failed":
            db.conn.executemany(
                "INSERT INTO topic_evidence(run_id, topic_id, evidence_id, member, field, idx) VALUES (?,?,?,?,?,?)",
                [(run_id, t.topic_id, eid, res.member_by_id[eid], slot.field, 0) for slot in checks.page_refs(page) for eid in slot.refs if eid in res.member_by_id])
        db.conn.execute("UPDATE topics SET status=?, final_round=?, title=?, summary=?, checks_json=? WHERE run_id=? AND topic_id=?",
                        (res.status, res.final_round, page.title if page else None, page.summary if page else None,
                         cr.dump(res.checks), run_id, t.topic_id))
