"""작성자 선택 칸 검사(2026-12-02, 상세 본문 추천안 R 2단계): `sections[].figures`·`glance` → V1~V5를 통과한 것만 남긴다.

반드시 지켜져야 하는 것은 프롬프트가 아니라 여기서 지킨다. 통과 못 한 그림·줄은 버리고(글은 그대로 발행) 버린 이유를 돌려준다.
- V1 인용 구절(quotes)은 이 페이지 summary·단락 문장(형광 == 제외) 또는 이 토픽 근거 원문(pack)의 부분 문자열
- V2 그림·줄에 찍히는 모든 숫자(제목·메모·열 이름·행 이름·값, lead·text)가 인용 안에 있음. date는 "M월 D일"(또는 같은 날짜 표기)이 인용에 있음
- V3 refs는 인용 구절이 든 단락의 근거 id 또는 인용이 든 근거 원문의 id 안(요약에만 있으면 페이지 단락 근거 안)
- V4 위치(after)·유형별 모양(행 수, 값 개수, compare 열 수, 수치로 읽힘, 비율 0~100, date는 사건 흐름 절), 페이지 상한, head_tiles와 겹침
- V5 값은 인용 안의 글자 그대로(그림 행 값, lead. 전후 lead는 양쪽 각각)
"""

from __future__ import annotations

import re
from typing import Any

from ..core.artifacts_brief import Section, TopicPage
from ..core.artifacts_figures import Figure, GlanceLine

NUM = re.compile(r"\d[\d.,]*")
ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
ROWS = {"compare": (2, 4), "funnel": (2, 4), "share": (1, 4), "scale": (2, 6), "rank": (2, 6), "change": (1, 3),
        "date": (1, 1), "facts": (2, 3)}
PLOTTED = {"compare", "funnel", "share", "scale", "rank"}  # 값이 길이·위치가 되는 유형(수치로 읽혀야 함)


def plain(text: str) -> str:
    return text.replace("==", "")


def numbers(text: str) -> list[str]:
    return [t.rstrip(".,") for t in NUM.findall(text) if t.rstrip(".,")]


def num_value(v: str) -> float | None:
    """그림 위치용 수치(빌드의 num()과 같은 규칙: 만·쉼표). 읽을 수 없으면 None."""
    s = v.replace(",", "")
    if m := re.search(r"(\d+)만(\d+)", s):
        return int(m[1]) * 10000 + int(m[2])
    if m := re.search(r"(\d+(?:\.\d+)?)\s*만", s):
        return float(m[1]) * 10000
    m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
    return float(m[0]) if m else None


def _body(page: TopicPage, pack: dict[str, Any] | None = None) -> list[tuple[str, list[str]]]:
    """(문장 덩어리, 그 근거 id) — summary는 근거가 없어 페이지 단락 근거 전체로 본다. pack(근거 id → EvidenceItem 목록)이
    있으면 근거 원문도 덩어리로 넣는다(12/2 운영 모델 시험: 모델이 단락 대신 근거 원문을 인용하는 경우가 대부분이었음)."""
    all_refs = sorted({r for s in page.sections for p in s.paragraphs for r in p.refs})
    out = [(plain(page.summary), all_refs)] + [(plain(p.text), list(p.refs)) for s in page.sections for p in s.paragraphs]
    return out + [(" ".join(getattr(x, "text", "") for x in v), [eid]) for eid, v in (pack or {}).items()]


def _quotes_ok(quotes: list[str], body: list[tuple[str, list[str]]]) -> tuple[list[str], set[str]]:
    """V1: 부분 문자열이 아닌 인용 목록, 인용이 든 덩어리들의 근거 id 합."""
    bad, refs = [], set()
    for q in quotes:
        hits = [rs for txt, rs in body if q.strip() and q.strip() in txt]
        if not hits:
            bad.append(q)
        for rs in hits:
            refs |= set(rs)
    return bad, refs


def _date_ok(iso: str, qs: str) -> bool:
    m = ISO.match(iso.strip())
    if not m:
        return False
    _, mo, d = (int(x) for x in m.groups())
    return f"{mo}월 {d}일" in qs or iso in qs or f"{mo}.{d}" in qs


def _shape(f: Figure, sec: Section) -> list[str]:
    errs = []
    lo, hi = ROWS[f.kind]
    if not lo <= len(f.rows) <= hi:
        errs.append(f"V4 행 {len(f.rows)}개({f.kind}는 {lo}~{hi})")
    if not 0 <= f.after < len(sec.paragraphs):
        errs.append(f"V4 after {f.after}: 단락 범위 밖")
    want = len(f.cols) if f.kind == "compare" else 2 if f.kind == "change" else 1
    if f.kind == "compare" and not 1 <= len(f.cols) <= 3:
        errs.append("V4 compare 열 이름 1~3개")
    if any(len(r.values) != want for r in f.rows):
        errs.append(f"V4 값 개수: 행마다 {want}개")
    if f.kind in PLOTTED and any(num_value(v) is None for r in f.rows for v in r.values):
        errs.append("V4 수치로 읽히지 않는 값")
    if f.kind == "share" and any("%" not in v or not 0 <= (num_value(v) or -1) <= 100 for r in f.rows for v in r.values):
        errs.append("V4 share 값은 0~100%")
    if f.kind == "date" and (sec.visual != "events" or not all(ISO.match(r.values[0].strip()) for r in f.rows)):
        errs.append("V4 date는 사건 흐름 절에 YYYY-MM-DD로만")
    if sum(r.em for r in f.rows) > 1:
        errs.append("V4 em은 하나까지")
    return errs


def _texts(f: Figure) -> list[str]:
    out = [f.title, f.note, *f.cols]
    for r in f.rows:
        out.append(r.label)
        out += [] if f.kind == "date" else r.values
    return out


def check_figure(f: Figure, sec: Section, body: list[tuple[str, list[str]]], tiles: set[str]) -> list[str]:
    errs = _shape(f, sec)
    bad, ok_refs = _quotes_ok(f.quotes, body)
    errs += [f"V1 인용이 본문에 없음: {q[:40]}" for q in bad]
    qs = " ".join(f.quotes)
    for s in _texts(f):
        errs += [f"V2 숫자 '{t}'가 인용에 없음 ({s[:30]})" for t in numbers(s) if t not in qs]
    if f.kind == "date":
        errs += [f"V2 날짜 {r.values[0]}가 인용에 없음" for r in f.rows if not _date_ok(r.values[0], qs)]
    else:
        errs += [f"V5 값 '{v}'가 인용 글자 그대로가 아님" for r in f.rows for v in r.values if v.strip() not in qs]
    errs += [f"V3 근거 {r}가 인용 단락의 근거 밖" for r in f.refs if r not in ok_refs]
    vals = {v.strip() for r in f.rows for v in r.values}
    if f.kind != "facts" and tiles and vals <= tiles:
        errs.append("V4 핵심 수치(head_tiles)와 같은 값만")
    if f.kind not in ("facts", "date") and vals and all(any(v in c for c in _visual_cells(sec)) for v in vals):
        errs.append("V4 그 절의 표·막대·타일과 같은 값만")
    return errs


def _visual_cells(sec: Section) -> list[str]:
    """그 절 visual(표·막대·타일)에 이미 찍힌 칸 글자들(같은 값을 그림으로 다시 그리지 않게)."""
    out = [c for row in (sec.table.rows if sec.table else []) for c in row]
    out += [str(it.value) for it in (sec.bars.items if sec.bars else [])]
    return out + [t.value for t in sec.tiles]


def check_glance(g: GlanceLine, body: list[tuple[str, list[str]]], tiles: set[str]) -> list[str]:
    bad, ok_refs = _quotes_ok(g.quotes, body)
    errs = [f"V1 인용이 본문에 없음: {q[:40]}" for q in bad]
    qs = " ".join(g.quotes)
    errs += [f"V2 숫자 '{t}'가 인용에 없음 ({s[:30]})" for s in (g.lead, g.text) for t in numbers(s) if t not in qs]
    parts = [x.strip() for x in re.split(r"→| vs | / ", g.lead)]  # 전후·대비 lead는 양쪽 각각 글자 그대로
    if numbers(g.lead):
        errs += [f"V5 lead '{x}'가 인용 글자 그대로가 아님" for x in parts if x and x not in qs]
    errs += [f"V3 근거 {r}가 인용 단락의 근거 밖" for r in g.refs if r not in ok_refs]
    if g.lead.strip() in tiles:
        errs.append("V4 lead가 핵심 수치(head_tiles) 값과 같음")
    if not g.lead.strip() or not g.text.strip():
        errs.append("V4 빈 lead·text")
    return errs


def screen(page: TopicPage, figures_max: int, glance_max: int, pack: dict[str, Any] | None = None) -> tuple[TopicPage, list[dict[str, Any]]]:
    """검사를 통과한 그림·줄만 남긴 페이지와 버린 내역({where, kind, title, errors}). 상한을 넘는 것은 앞에서부터 남긴다."""
    body = _body(page, pack)
    tiles = {t.value.strip() for t in page.head_tiles}
    dropped: list[dict[str, Any]] = []
    kept_n, seen = 0, set()
    secs = []
    for i, s in enumerate(page.sections):
        keep = []
        for k, f in enumerate(s.figures):
            f = f if f.kind == "compare" or not f.cols else f.model_copy(update={"cols": []})  # compare 밖 열 이름은 쓰지 않으므로 지움
            errs = check_figure(f, s, body, tiles)
            sig = (f.kind, tuple(v for r in f.rows for v in r.values))
            if not errs and sig in seen:
                errs = ["V4 같은 그림 중복"]
            if not errs and kept_n >= figures_max:
                errs = [f"V4 페이지 그림 상한 {figures_max}개 넘음"]
            if errs:
                dropped.append({"where": f"sections[{i}].figures[{k}]", "kind": f.kind, "title": f.title, "errors": errs})
                continue
            seen.add(sig)
            kept_n += 1
            keep.append(f)
        secs.append(s if keep == list(s.figures) else s.model_copy(update={"figures": keep}))
    glance = []
    for k, g in enumerate(page.glance):
        errs = check_glance(g, body, tiles)
        if not errs and len(glance) >= glance_max:
            errs = [f"V4 한눈에 상한 {glance_max}줄 넘음"]
        if not errs and any(g.lead.strip() == x.lead.strip() for x in glance):
            errs = ["V4 같은 lead 중복"]
        if errs:
            dropped.append({"where": f"glance[{k}]", "kind": "glance", "title": g.lead, "errors": errs})
            continue
        glance.append(g)
    if not dropped:
        return page, []
    return page.model_copy(update={"sections": secs, "glance": glance}), dropped
