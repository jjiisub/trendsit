# TrendsIT 사이트 빌드(S6a). 실행: uv run python site_src/build.py [--data data/site.json] [--out site]
# 입력: trendsit export가 만든 data/site.json / 출력: site/ 전체를 임시 폴더에 만든 뒤 한 번에 교체(실패하면 이전 사이트 그대로).
# 디자인 시스템 v1(docs/reference/s6_design/DESIGN.md)의 마크업. 표준 라이브러리만, 사이트에 JS 없음.
import argparse
import datetime
import hashlib
import html
import json
import math
import os
import pathlib
import re
import shutil
import sys
import tempfile
from types import SimpleNamespace

import build_runs

SRC = pathlib.Path(__file__).resolve().parent
ROOT = SRC.parent
SITE_URL = "https://trendsit.jiseop.com"
DEFAULT_DESC = "로컬 AI가 매주 정리하는 개인 기술 브리핑"
CH_ORDER = ["text", "video", "github"]
STATUS_LABELS = {"ok": "정상", "partial": "일부 실패", "failed": "실패", "skipped": "건너뜀", "stopped": "중단", "running": "실행 중"}
TABS = [("briefing", "/", "브리핑"), ("sources", "/sources/", "소스"), ("keywords", "/keywords/", "키워드"), ("runs", "/runs/", "실행 기록")]
FONT_CSS = "".join(
    f'@font-face{{font-family:"Pretendard";font-weight:{w};font-display:swap;src:url("fonts/Pretendard-{n}.woff2") format("woff2")}}\n'
    for w, n in ((400, "Regular"), (500, "Medium")))
C = SimpleNamespace()  # 한 번의 빌드 동안 쓰는 색인(load가 채움)


class BuildError(Exception):
    pass


# ---------------------------------------------------------------- 문자열 도우미(한국어 조판: DESIGN 3장)
def link(url):
    """수집한 URL은 http(s)만 링크로 쓴다(javascript: 등은 링크 없이 글자만). 아니면 None."""
    return url if isinstance(url, str) and re.match(r"https?://", url, re.I) else None


def esc(s):
    """이스케이프. 원문 글자(&amp; 등 포함)는 그대로 화면에 보이게 한 번만 이스케이프."""
    return html.escape(str(s), quote=True)


# 숫자·영문 토큰. 뒤에 붙은 한두 글자 조사·단위(26%만이, 7500억개, AI가)도 함께 묶는다(그 사이에서 줄이 갈리지 않게)
TOKEN_RE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9.%$+\-_/:,~]*[A-Za-z0-9%)]|[A-Za-z0-9]{2,})(?:[가-힣]{1,2}(?![가-힣]))?")
# 공백 없는 "A·B·C" 묶음, 여는 괄호 + 바로 뒤 글자(WebKit은 U+2060으로는 안 묶임: U1-F6). 숫자·영문 토큰보다 먼저 본다
GROUP_RE = re.compile(r"[^\s()·]+(?:·[^\s()·]+)+|\([^\s()]{1,20}(?![^\s()])\)?(?:[가-힣]{1,2}(?![가-힣]))?")


def nb_tokens(s):
    """숫자·영문 토큰(20자 이하), 공백 없는 가운뎃점 묶음(32자 이하), 여는 괄호와 뒤 글자를 줄에서 쪼개지지 않게 묶는다.
    이미 이스케이프된 문자열에 적용, 태그 안과 엔티티(&#x27; &quot; &amp; 등)는 건드리지 않음."""
    def rep(m):
        t = m.group(0)
        return t if len(t) > 20 or "&" in t else f'<span class="nb">{t}</span>'

    def grp(m):
        t = m.group(0)
        return f'<span class="nb">{t}</span>' if len(t) <= 32 else TOKEN_RE.sub(rep, t)

    def text(p):
        out, i = "", 0
        for m in GROUP_RE.finditer(p):
            out += TOKEN_RE.sub(rep, p[i:m.start()]) + grp(m)
            i = m.end()
        return out + TOKEN_RE.sub(rep, p[i:])
    return "".join(p if re.fullmatch(r"<[^>]+>|&#?\w+;", p) else text(p) for p in re.split(r"(<[^>]+>|&#?\w+;)", s) if p)


def title_html(s):
    """제목 글자: 이스케이프 + 묶기(제목에서도 숫자·괄호·가운뎃점이 쪼개지지 않게, U2-09)."""
    return nb_tokens(esc(s))


def mark(m):
    """==형광== 한 구절. 토픽 한 쪽 안에서 같은 구절이 다시 나오면 형광 없이 글자만(U2-12, 첫 번째만)."""
    seen = getattr(C, "hl_seen", None)
    if seen is not None:
        if m.group(1) in seen:
            return m.group(1)
        seen.add(m.group(1))
    return f'<mark class="hl">{m.group(1)}</mark>'


def rich(s):
    """==형광== → mark, 짝 없이 남은 == 지움(코드 안 제외, U2-02), 숫자·영문 토큰 묶기, `코드` → code.ic."""
    out = re.sub(r"(`[^`]*`)|==", lambda m: m.group(1) or "", re.sub(r"==(.+?)==", mark, esc(s)))
    out = nb_tokens(out)
    return re.sub(r"`([^`]+)`", lambda m: '<code class="ic">' + re.sub(r"</?span[^>]*>", "", m.group(1)) + "</code>", out)


def plain(s):
    return str(s).replace("==", "").replace("`", "")


def md(date_str):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date_str or "")
    return f"{int(m[2])}.{int(m[3])}" if m else (date_str or "")


def mdhm(ts):
    m = re.match(r"\d{4}-(\d{2})-(\d{2})T(\d{2}:\d{2})", ts or "")
    return f"{int(m[1])}.{int(m[2])} {m[3]}" if m else (ts or "")


SEP = ' <span class="sep">/</span> '


def meta_line(parts):
    return SEP.join(parts)


# ---------------------------------------------------------------- 데이터 색인
def load(d):
    for k in ("meta", "weeks", "topics", "repos", "sources", "keywords", "runs", "run_weeks"):
        if k not in d:
            raise BuildError(f"site.json에 {k} 칸이 없음")
    if not d["weeks"]:
        raise BuildError("site.json에 주가 없음")
    C.d = d
    C.topics = {t["id"]: t for t in d["topics"]}
    C.weeks = {w["id"]: w for w in d["weeks"]}
    C.chl = d["meta"]["channel_labels_topic"]
    C.signals = d["meta"]["signal_labels"]
    C.rws = {r["week"]: r for r in d["run_weeks"]}
    C.runs = {r["id"]: r for r in d["runs"]}
    C.latest = d["weeks"][0]


def src_order(t):
    """토픽 안 출처의 화면 번호: 채널 순서(글 → 영상 → 레포), 채널 안 id 순. {id: n}."""
    def key(s):
        m = re.search(r"\d+$", s["id"])
        return (CH_ORDER.index(s["channel"]), int(m[0]) if m else 0, s["id"])
    return {s["id"]: i + 1 for i, s in enumerate(sorted(t["sources"], key=key))}


def channel_counts(t):
    n = {c: 0 for c in CH_ORDER}
    for s in t["sources"]:
        n[s["channel"]] += 1
    return n


def shown_checks(t):
    """화면에 표시할 확인 필요 위치(절 밖): summary, title. '빠진 시각 요소: …' 등은 표시 안 함."""
    return [c for c in t.get("checks", []) if c in ("summary", "title")]


# ---------------------------------------------------------------- 페이지 틀
def header(active):
    links = "".join(f'<a href="{h}"{" aria-current=\"page\"" if k == active else ""}>{lb}</a>' for k, h, lb in TABS)
    return f'<header class="wrap top" id="top"><nav class="nav" aria-label="주 메뉴"><a class="wordmark" href="/">TrendsIT</a>{links}</nav></header>'


def last_updated():
    """마지막 갱신 = 공개된 주의 발행 시각과 실행 기록(시작·끝) 중 가장 늦은 것. 없으면 export 날짜."""
    ts = [x for r in C.d["runs"] for x in (r.get("at"), r.get("end")) if x] + [w["published_at"] for w in C.d["weeks"] if w.get("published_at")]
    return mdhm(max(ts)) if ts else md(C.d["meta"].get("generated_at"))


def weeks_nav(cur=None):
    """전 주차 목록(푸터·/week/). cur: 지금 보는 주 id(링크 대신 글자)."""
    items = "".join(f'<li><span class="wk-cur" aria-current="page">{esc(w["label"])}</span></li>' if w["id"] == cur
                    else f'<li><a href="{week_path(w)}">{esc(w["label"])}</a></li>' for w in C.d["weeks"])
    return f'<ol class="weeks">{items}</ol>'


def footer(active, week=None):
    """모든 쪽 공통 푸터(U3-F-08): 한 줄 + 마지막 갱신. 브리핑 쪽은 전 주차 목록(U1-F3)."""
    wk = (f'<nav class="foot-wk" aria-label="전체 주차"><p class="foot-t"><a href="/week/">전체 주차</a></p>{weeks_nav(week)}</nav>'
          if active in ("briefing", "") else "")
    return (f'<footer class="wrap foot meta">{wk}<p>TrendsIT, {DEFAULT_DESC}{SEP}'
            f'<span class="nb">마지막 갱신 {esc(last_updated())}</span></p></footer>')


def page(title, body, active, path, desc=DEFAULT_DESC, week=None):
    return (
        '<!doctype html>\n<html lang="ko"><head><meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{esc(title)}</title>\n"
        '<link rel="icon" href="/favicon.ico" sizes="any"><link rel="icon" href="/favicon.svg" type="image/svg+xml">\n'
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png"><meta name="theme-color" content="#ffffff">\n'
        f'<meta name="description" content="{esc(desc)}">\n'
        '<meta property="og:type" content="website"><meta property="og:site_name" content="TrendsIT">\n'
        f'<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}">\n'
        f'<meta property="og:url" content="{SITE_URL}{esc(path)}"><meta property="og:image" content="{SITE_URL}/og-image.png">\n'
        '<meta name="twitter:card" content="summary_large_image">\n'
        f'<link rel="stylesheet" href="/assets/{C.css_name}">\n'
        f"</head><body>{header(active)}{body}{footer(active, week)}</body></html>\n")


def write(rel, content):
    path = C.out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_bytes(rel, content):
    path = C.out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def week_path(w):
    return f'/week/{w["id"]}/'


def topic_path(t):
    return f'/topic/{t["id"]}/'


# ---------------------------------------------------------------- 인용, 도식
def cite(t, sid, ctr):
    """인용 번호 + 툴팁(마우스·앵커 위치 지원에서만 보임). 번호를 누르면 출처 목록 항목(#src-id)."""
    s, n, k = C.srcs[sid], C.nums[sid], next(ctr)
    meta = " / ".join(x for x in (C.chl[s["channel"]], s.get("site"), md(s.get("date"))) if x)
    go = f'<a class="tip-go" href="{esc(s["url"])}" rel="noopener">원문 열기</a>' if link(s.get("url")) else ""
    return (f'<span class="cite" id="c-{k}"><a class="ref" href="#src-{esc(sid)}" aria-label="출처 {n}" aria-describedby="tip-{k}">[{n}]</a>'
            f'<span class="tip" id="tip-{k}" role="tooltip"><span class="tip-m">{esc(meta)}</span><span class="tip-t">{esc(s.get("title") or "")}</span>'
            f'<span class="tip-a">{go}<a class="tip-l" href="#src-{esc(sid)}">출처 목록 [{n}]</a></span></span></span>')


def cites(t, refs, ctr):
    """인용 묶음은 화면 번호 오름차순(U2-10)."""
    return "".join(cite(t, r, ctr) for r in sorted((r for r in refs if r in C.srcs), key=C.nums.get))


def with_end(raw, tail):
    """원문 끝 어절 + &nbsp; + tail(인용 등)을 nb-end로 묶어 번호만 다음 줄로 넘어가지 않게. 마지막 어절이 한 음절이면 앞 어절까지.
    어절은 rich 변환 전의 원문에서 고른다(변환 뒤 HTML에서 고르면 <span class=...> 속을 잘라 마크업이 깨짐).
    ==형광==·`코드` 안의 공백은 끊는 자리가 아니고, 끝 덩어리가 24자를 넘으면 묶지 않고 인용만 붙인다."""
    raw = raw.strip()
    spans = [m.span() for m in re.finditer(r"==.+?==|`[^`]+`", raw)]
    cuts = [m.end() for m in re.finditer(r"\s+", raw) if not any(a < m.start() < b for a, b in spans)]
    start = cuts[-1] if cuts else 0
    if re.fullmatch(r"[가-힣][.,]?", raw[start:]):
        start = cuts[-2] if len(cuts) > 1 else 0
    if len(raw) - start > 24:
        return f'{rich(raw)}<span class="nb-end">&nbsp;{tail}</span>'
    return f'{rich(raw[:start])}<span class="nb-end">{rich(raw[start:])}&nbsp;{tail}</span>'


def para_html(t, p, ctr, chk=""):
    return f'<p class="dp">{with_end(p["text"], cites(t, p["refs"], ctr) + chk)}</p>'


def bar_value(it, unit):
    v = it["value"]
    if isinstance(v, (int, float)):
        return f"{v:g}{unit}"
    return f"{v}{unit}" if unit and re.fullmatch(r"[\d.,]+", v.strip()) else str(v)


def bars_html(t, g, ctr):
    nums = [float(m[0].replace(",", "")) if (m := re.search(r"\d[\d,]*\.?\d*", str(it["value"]))) else 0.0 for it in g["items"]]
    mx = max(nums, default=0) or 1
    rows = "".join(
        f'<div class="bar-row{" em" if it.get("emphasis") else ""}{" base" if it.get("baseline") else ""}"><span class="bar-l">{esc(it["label"])}</span>'
        f'<span class="bar-v">{esc(bar_value(it, g.get("unit") or ""))}</span><span class="bar-track"><span class="bar-fill" style="width:{max(2, round(n / mx * 100))}%"></span></span></div>'
        for it, n in zip(g["items"], nums))
    src = ""
    if g.get("ref") in C.srcs:
        src = f'<p class="dg-s">출처 {cite(t, g["ref"], ctr)}</p>'
    return f'<figure class="dg dg-bars"><figcaption class="dg-t">{title_html(g["title"])}</figcaption>{ctx_p(g)}<div class="bars">{rows}</div>{src}</figure>'


EVIDENCE_ID_RE = re.compile(r"\s*\[\s*(?:it|og|vd|rp|sl):[\w./#@:-]+(?:\s*,\s*(?:it|og|vd|rp|sl):[\w./#@:-]+)*\s*\]")


def ctx_p(g):
    """도식 설명 끝의 내부 근거 id([it:8#q2] 등)는 공개 화면에 내지 않는다."""
    ctx = EVIDENCE_ID_RE.sub("", g.get("context") or "").strip()
    return f'<p class="dg-c">{rich(ctx)}</p>' if ctx else ""


NUM_CELL_RE = re.compile(r"[~≈<>±+\-]?\s?[$]?\d[\d.,]*\s?(?:%|%p|배|x|×|[KMBTkmb]|ms|초|분|시간|개|건|명|달러|원|점)?")


def table_html(t, g, ctr):
    """모바일은 글자 칸 줄바꿈(U2-03), 숫자만인 칸은 nowrap·오른쪽 정렬, 2열 표는 PC에서 폭을 줄임(U2-15), 메모 뒤 출처 번호(U2-04)."""
    heads = "".join(f"<th>{esc(c)}</th>" for c in g["columns"])
    td = lambda c: f'<td class="num">{esc(c)}</td>' if NUM_CELL_RE.fullmatch(str(c).strip()) else f"<td>{rich(c)}</td>"  # noqa: E731
    rows = "".join(f'<tr><th scope="row">{rich(row[0])}</th>' + "".join(td(c) for c in row[1:]) + "</tr>" for row in g["rows"])
    src = cites(t, g.get("refs") or [], ctr)
    note = SEP.join(x for x in (esc(g.get("note") or ""), f"출처 {src}" if src else "") if x)
    note = f'<p class="dg-s">{note}</p>' if note else ""
    return (f'<figure class="dg dg-table"><figcaption class="dg-t">{title_html(g["title"])}</figcaption>'
            f'<div class="cmpt-wrap"><table class="cmpt{" n2" if len(g["columns"]) == 2 else ""}"><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table></div>{note}</figure>')


def tile_html(x, t, ctr):
    return (f'<div class="tile"><span class="tile-v">{rich(x["value"])}</span><span class="tile-l">{title_html(x["label"])}</span>'
            f'<span class="tile-s">{title_html(x.get("note") or "")}<span class="nb-end">{cites(t, x["refs"], ctr)}</span></span></div>')  # 인용은 보조 줄 끝(U2-16)


def tiles_wrap_html(items, t, ctr):
    return f'<div class="tiles n{len(items)}">' + "".join(tile_html(x, t, ctr) for x in items) + "</div>"


def events_html(t, g, ctr):
    rows = ""
    for it in g["items"]:
        tail = ""
        if it.get("ref") in C.srcs:
            tail = " " + cite(t, it["ref"], ctr)
        elif it.get("topic_id"):
            tail = ' <span class="ev-prev">지난 토픽</span>'
        rows += f'<li><span class="ev-d">{md(it["date"])}</span><span class="ev-t">{rich(it["text"])}{tail}</span></li>'
    return (f'<figure class="dg dg-events"><figcaption class="dg-t">{title_html(g["title"])}</figcaption>{ctx_p(g)}<ol class="events">{rows}</ol>'
            '<p class="dg-s">출처는 항목마다 번호로, 날짜는 각 출처 기준</p></figure>')


def visual_html(t, sec, ctr):
    v = sec.get("visual")
    if not v:
        return ""
    if v["type"] == "bars":
        return bars_html(t, v, ctr)
    if v["type"] == "table":
        return table_html(t, v, ctr)
    if v["type"] == "tiles":
        return f'<figure class="dg dg-tiles">{tiles_wrap_html(v["items"], t, ctr)}</figure>'
    if v["type"] == "events":
        return events_html(t, v, ctr)
    return ""


def slide_html(s, video_url):
    sl = s.get("slide")
    if not sl:
        return ""
    url = video_url
    cap_parts = [esc(sl["title"])] if sl.get("title") else []
    if sl.get("caption"):
        cap_parts.append(esc(sl["caption"]))
    time_text = f"슬라이드 {esc(mmss(sl['sec']))}"
    time_link = f'<a href="{esc(url)}&t={sl["sec"]}s">{time_text}</a>' if url and link(url) else time_text
    cap = meta_line([time_link, *cap_parts])
    img = f'/assets/slides/{esc(sl["image"].split("/")[-1])}'
    return (f'<figure class="simg"><a class="simg-zoom" href="{img}"><img src="{img}" width="960" height="540" '
            f'loading="lazy" alt="슬라이드: {esc(sl.get("title") or "")}"></a><figcaption>{cap}</figcaption></figure>')


def video_secs_html(s, video_url):
    """006-B1-1: 라벨을 span.vt-x 하나로 감싼다. .nb 강조 스팬이 섞여도(grid가 직계 자식만 칸으로 삼음) 깨지지 않게."""
    secs = s.get("video_secs") or []
    if not secs or not video_url:
        return ""
    rows = "".join(vrow(video_url, m, "vx" if m.get("slide") else "") for m in secs)
    return f'<p class="vgo-k">이 절의 영상 구간 (유튜브에서 열림)</p><ol class="vgo" aria-label="영상 구간">{rows}</ol>'


# ---------------------------------------------------------------- 토픽
def follow_html(t):
    """지난 흐름 링크(홈 목록·토픽 머리 공통, U1-F5·U2-17). 대상이 없으면 빈 글자."""
    r = t.get("relation", {})
    prev = C.topics.get(r.get("topic_id")) if r.get("type") == "follow_up" else None
    if not prev:
        return ""
    wk = C.weeks[prev["week"]]["label"]
    return f'<p class="follow">지난 흐름 <a href="{topic_path(prev)}">{esc(wk)} ‘{title_html(prev["title"])}’</a></p>'


def check_count(t):
    """화면에 보이는 확인 필요 위치 수(.chk 수와 같음, C-9)."""
    return sum(1 for s in t["sections"] if s.get("check")) + len(shown_checks(t))


def check_badge(t, href):
    """확인 필요는 개수 있는 배지 하나로(홈·토픽·레포 같은 .check 표기, U1-F4). 위치가 있으면 모음(#chk-list)으로 링크."""
    n = check_count(t)
    if n:
        return f'<a class="check" href="{href}">확인 필요 {n}곳</a>'
    return '<span class="check">확인 필요</span>' if t.get("has_check") else ""


def source_line(t):
    """토픽 머리의 출처 한 줄(U2-06): 매체별 개수 + 날짜 범위, 출처 목록으로 링크."""
    groups = {}
    for s in sorted(t["sources"], key=lambda s: C.nums[s["id"]]):
        k = " ".join(x for x in (s.get("site"), C.chl[s["channel"]]) if x)
        groups[k] = groups.get(k, 0) + 1
    shown = [f"{esc(k)} {n}건" for k, n in list(groups.items())[:3]]
    rest = sum(list(groups.values())[3:])
    text = ", ".join(shown) + (f", 외 {rest}건" if rest else "")
    days = sorted(s["date"][:10] for s in t["sources"] if s.get("date"))
    span = "" if not days else md(days[0]) if days[0] == days[-1] else f"{md(days[0])} ~ {md(days[-1])}"
    return [f'출처 <a href="#h-src">{text}</a>', *([f'<span class="nb">{span}</span>'] if span else [])]


def topic_meta(t, read_min=None, href=None):
    """홈: 채널 구성 / 확인 필요 n곳. 토픽: 출처 한 줄 / 약 n분 / 확인 필요 n곳."""
    if read_min is None:
        n = channel_counts(t)
        parts = [f'<span class="chs">{" / ".join(f"{C.chl[c]} {n[c]}" for c in CH_ORDER if n[c])}</span>']
    else:
        parts = [*source_line(t), f'<span class="nb">약 {read_min}분</span>']
    badge = check_badge(t, href or f"{topic_path(t)}#chk-list")
    return f'<p class="tmeta meta">{meta_line(parts + ([badge] if badge else []))}</p>'


def chk_span(label):
    """절·제목·요약 끝의 확인 필요 표시. 문서 순서대로 번호를 매기고 모음 패널용으로 (번호, 위치 이름)을 쌓는다."""
    C.chks.append(label)
    return f'<span class="chk" id="chk-{len(C.chks)}">확인 필요</span>'


def check_list():
    """출처 위 '확인할 것 n곳' 모음(B3, U2-01): 위치 이름을 누르면 그 문장으로."""
    if not C.chks:
        return ""
    items = "".join(f'<li><a href="#chk-{k}">{x}</a></li>' for k, x in enumerate(C.chks, 1))
    return (f'<section class="sec chkl" id="chk-list" aria-labelledby="h-chk"><h2 class="sec-t" id="h-chk">확인할 것 {len(C.chks)}곳</h2>'
            f'<p class="meta">검수가 근거와 끝까지 맞추지 못한 문장. 출처 원문과 대조해 읽기</p><ol class="chkl-l">{items}</ol></section>')


def source_list(t):
    """채널 머리 없이 화면 번호 순으로 한 목록(QA-11). 영상 출처는 그 아래 전체 타임라인(5.8)."""
    items = ""
    for s in sorted(t["sources"], key=lambda s: C.nums[s["id"]]):
        title = title_html(s.get("title") or s["id"])
        anchor = f'<a href="{esc(s["url"])}">{title}</a>' if link(s.get("url")) else title
        meta = " / ".join(x for x in (C.chl[s["channel"]], s.get("site"), md(s.get("date"))) if x)
        origin = ""
        if link(s.get("origin")):
            shown = re.sub(r"^https?://", "", s["origin"])
            origin = f'<p class="meta">원본 <a href="{esc(s["origin"])}">{esc(shown[:70])}</a></p>'
        tl = video_timeline_html(s) if s["channel"] == "video" else ""
        items += (f'<li id="src-{esc(s["id"])}" class="src"><span class="src-n">[{C.nums[s["id"]]}]</span>'
                  f'<div><p class="src-t">{anchor}</p><p class="meta">{esc(meta)}</p>{origin}{tl}</div></li>')
    out = f'<ol class="srcs">{items}</ol>'
    return f'<section class="sec sources" aria-labelledby="h-src"><h2 class="sec-t" id="h-src">출처</h2>{out}</section>'


def mmss(sec):
    m, s = divmod(int(sec), 60)
    return f"{m}:{s:02d}"


def vrow(url, m, cls, tail=""):
    """영상 구간 한 줄 전체가 링크(모바일 44px, U2-05)."""
    return (f'<li class="{cls}"><a class="vrow" href="{esc(url)}&t={m["sec"]}s"><span class="vt-t">{mmss(m["sec"])}</span>'
            f'<span class="vt-x">{rich(m.get("label", ""))}{tail}</span></a></li>')


def video_timeline_html(s):
    """영상 출처 아래 전체 타임라인(5.8). v1 토픽 데이터에는 timeline 칸이 없어 없으면 빈 글자."""
    marks = s.get("timeline") or []
    if not marks or not link(s.get("url")):
        return ""
    rows = "".join(vrow(s["url"], m, "slide" if m.get("slide") else "", ' <span class="nb">(슬라이드)</span>' if m.get("slide") else "") for m in marks)
    return f'<p class="vgo-k">영상 타임라인 (유튜브에서 열림)</p><ol class="vtl" aria-label="영상 타임라인">{rows}</ol>'


def topic_read_minutes(t):
    chars = len(re.sub(r"\s", "", plain(t["title"]))) + len(re.sub(r"\s", "", plain(t["summary"])))
    for s in t["sections"]:
        chars += sum(len(re.sub(r"\s", "", plain(p["text"]))) for p in s["paragraphs"])
    return max(1, math.ceil(chars / 500))


def video_url_of(t):
    return next((s["url"] for s in t["sources"] if s["channel"] == "video" and link(s.get("url"))), None)


def section_html(t, s, idx, video_url, ctr):
    head = title_html(s["heading"])
    chk = chk_span(f'<span class="chkl-n">{idx + 1:02d}</span><span>{head}</span>') if s.get("check") else ""
    paras = s["paragraphs"]
    inner = para_html(t, paras[0], ctr, chk) if paras else ""
    inner += visual_html(t, s, ctr)
    inner += "".join(para_html(t, p, ctr) for p in paras[1:])
    inner += slide_html(s, video_url)
    inner += video_secs_html(s, video_url)
    return f'<section class="dsec" id="sec-{idx}"><h2 class="dsec-t">{head}</h2>{inner}</section>'


def topic_pn(t, w):
    """같은 주 이전·다음 토픽 + 쪽 끝 이동(목록으로·맨 위로, U2-11)."""
    pn = ""
    ids = w["topic_ids"]
    i = ids.index(t["id"])
    if len(ids) > 1:
        nav_link = lambda tid, cls, k: (f'<a class="{cls}" href="{topic_path(C.topics[tid])}"><span class="pn-k">{k}</span>'  # noqa: E731
                                    f'<span class="pn-t">{title_html(C.topics[tid]["title"])}</span></a>')
        pn = ('<nav class="pn" aria-label="같은 주 토픽">' + (nav_link(ids[i - 1], "pn-prev", "이전 토픽") if i else "<span></span>")
              + (nav_link(ids[i + 1], "pn-next", "다음 토픽") if i + 1 < len(ids) else "") + "</nav>")
    return pn + f'<nav class="endnav" aria-label="쪽 끝"><a href="{week_path(w)}">{esc(w["label"])} 목록으로</a><a href="#top">맨 위로</a></nav>'


def render_topic(t):
    C.srcs = {s["id"]: s for s in t["sources"]}
    C.nums = src_order(t)
    C.chks, C.hl_seen = [], set()  # 확인 필요 위치, 이 쪽에서 이미 형광을 칠한 구절
    ctr = iter(range(1, 10**6))
    w = C.weeks[t["week"]]
    checks = shown_checks(t)
    video_url = video_url_of(t)
    # 문서 순서대로 번호를 매긴다(제목·요약이 절보다 먼저 와서 ⚠면 #chk-1이 그쪽을 가리켜야 함)
    title_chk = chk_span('<span class="chkl-n"></span><span>제목</span>') if "title" in checks else ""
    summary = rich(t["summary"])
    summary_chk = chk_span('<span class="chkl-n"></span><span>요약</span>') if "summary" in checks else ""
    tiles = tiles_wrap_html(t["head_tiles"], t, ctr) if t.get("head_tiles") else ""  # 문서 순서(형광 첫 번째·인용 id)
    secs_html = "".join(section_html(t, s, i, video_url, ctr) for i, s in enumerate(t["sections"]))
    body = (
        f'<main class="wrap topic"><article><div class="mini" aria-hidden="true"><a class="mini-t" href="#top" tabindex="-1">{esc(t["title"])}</a>'
        f'<a class="mini-s" href="#h-src" tabindex="-1">출처 {len(t["sources"])}</a></div>'
        f'<p class="back meta"><a href="{week_path(w)}">{esc(w["label"])} 브리핑</a></p>'
        f'<h1 class="tt ttl">{title_html(t["title"])}{title_chk}</h1><p class="ts">{summary}{summary_chk}</p>'
        f'{topic_meta(t, topic_read_minutes(t), "#chk-list")}{follow_html(t)}'
        + (f'<div class="tiles-wrap">{tiles}</div>' if tiles else "")
        + secs_html + check_list() + source_list(t) + topic_pn(t, w) + "</article></main>")
    C.hl_seen = None
    return page(f'{plain(t["title"])} - TrendsIT', body, "briefing", topic_path(t), plain(t["summary"])[:120], week=t["week"])


# ---------------------------------------------------------------- 홈·주차
def read_minutes(w):
    chars = 0
    for tid in w["topic_ids"]:
        chars += sum(len(re.sub(r"\s", "", plain(x))) for x in (C.topics[tid]["title"], C.topics[tid]["summary"]))
        chars += sum(len(re.sub(r"\s", "", plain(p["text"]))) for s in C.topics[tid]["sections"] for p in s["paragraphs"])
    return max(1, math.ceil(chars / 500))


REPO_SIGNALS = {"trending": None, "release": "이번 주 새 릴리스"}  # 화면 표시 이름(U1-F11): 트렌딩은 목록 자체라 표시 안 함


def repo_html(r):
    """신호 글자를 메타 줄로(QA-14): 이번 주 별 / 신호 / 관련 토픽을 ' / '로(가운뎃점 없음). needs_check는 .check 유지.
    이름 링크가 항목 전체를 덮는다(U1-F10)."""
    name = esc(r["name"])
    name = f'<a href="{esc(r["url"])}">{name}</a>' if link(r.get("url")) else name
    what = f'<p class="rp-w">{rich(r["what"])}</p>' if r.get("what") else ""
    parts = []
    if r.get("stars_7d"):
        parts.append(f'<span class="nb">이번 주 별 {esc(r["stars_7d"])}</span>')
    label = REPO_SIGNALS.get(r.get("signal"), C.signals.get(r.get("signal"), r.get("signal")))
    if label:
        parts.append(f'<span class="check">{esc(label)}</span>' if r["signal"] == "needs_check" else esc(label))
    rel = C.topics.get(r.get("topic_id"))
    if rel:
        parts.append(f'<span class="rp-rel">관련 토픽 <a href="{topic_path(rel)}">{title_html(rel["title"])}</a></span>')
    meta = f'<p class="rp-m meta">{meta_line(parts)}</p>' if parts else ""
    return f'<li class="rp"><p class="rp-h"><span class="rp-n">{name}</span></p>{what}{meta}</li>'


def pub_text(ts):
    m = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})", ts or "")
    return f"{md(m[1])}({build_runs.WEEKDAY[datetime.date.fromisoformat(m[1]).weekday()]}) {m[2]}" if m else ""


def week_nav(w):
    """주차 이동 줄(44px, U1-F2·F9): 지난 주차 / 다음 주차 / 최신. 가장 오래된 주에는 '지난 주차'가 없다(A5)."""
    ws = C.d["weeks"]
    i = ws.index(w)
    links = []
    if i + 1 < len(ws):
        links.append(f'<a class="wk-prev" href="{week_path(ws[i + 1])}">← 지난 주차 <span class="wk-l">{esc(ws[i + 1]["label"])}</span></a>')
    if i:
        links.append(f'<a class="wk-next" href="{week_path(ws[i - 1])}">다음 주차 <span class="wk-l">{esc(ws[i - 1]["label"])}</span> →</a>')
    if i > 1:
        links.append(f'<a class="wk-last" href="/">최신 <span class="wk-l">{esc(ws[0]["label"])}</span></a>')
    return f'<nav class="wknav" aria-label="주차 이동">{"".join(links)}</nav>' if links else ""


def topic_item(t):
    return (f'<li class="it"><h3 class="it-t ttl"><a href="{topic_path(t)}">{title_html(t["title"])}</a></h3><p class="it-s">{rich(t["summary"])}</p>'
            f'{topic_meta(t)}{follow_html(t)}</li>')


def render_week(w, path):
    ts = [C.topics[i] for i in w["topic_ids"]]
    repos = [r for r in C.d["repos"] if r["week"] == w["id"]]
    if ts:
        legend = ('<p class="sec-d meta">확인 필요: 검수가 근거와 끝까지 맞추지 못한 문장 수. 누르면 그 토픽의 모음으로</p>'
                  if any(check_count(t) for t in ts) else "")
        topics_body = legend + f'<ol class="list">{"".join(topic_item(t) for t in ts)}</ol>'
    else:
        topics_body = f'<p class="empty">이 주에 발행된 토픽 없음. 수집·분석 기록은 <a href="/runs/{w["id"]}/">실행 기록</a>에</p>'
    if repos:
        note = ("주간 기록이 없어 월간 목록으로 대신한다" if w.get("trending_approx") else "이번 주 늘어난 별 순서"
                + (". 토픽 근거로 쓰인 레포도 함께" if any(r.get("topic_id") in C.topics for r in repos) else ""))
        repo_body = f'<p class="sec-d meta">{note}</p><ol class="rp-list">{"".join(repo_html(r) for r in repos)}</ol>'
    else:
        repo_body = '<p class="sec-d meta">이 주는 트렌딩 기록이 없다</p>'
    meta = [esc(w["range"]), f'출처 {w["source_count"]}곳', f"전체 읽기 약 {read_minutes(w)}분"]
    pub = f'<p class="meta">발행 <span class="nb">{pub_text(w["published_at"])}</span></p>' if w.get("published_at") else ""
    body = (
        f'<main class="wrap home has-tabs"><section class="whead"><h1 class="wtitle">{esc(w["label"])}</h1>'
        f'<p class="meta wmeta">{meta_line(f"<span class=\"nb\">{x}</span>" for x in meta)}</p>{pub}{week_nav(w)}'
        '</section><span class="tab-anchor" id="topics"></span><span class="tab-anchor" id="repos"></span>'
        f'<nav class="tabs" aria-label="이번 주 섹션"><a class="tb-t" href="#topics">주요 토픽 {len(ts)}</a><a class="tb-r" href="#repos">트렌딩 레포 {len(repos)}</a></nav>'
        f'<div class="panels"><section class="panel" id="panel-topics" aria-labelledby="topics-t"><h2 class="sec-t" id="topics-t">주요 토픽 <span class="cnt">{len(ts)}</span></h2>{topics_body}</section>'
        f'<section class="panel" id="panel-repos" aria-labelledby="repos-t"><h2 class="sec-t" id="repos-t">트렌딩 레포 <span class="cnt">{len(repos)}</span></h2>{repo_body}</section></div></main>')
    return page(f'TrendsIT {w["label"]}', body, "briefing", path, f'{w["label"]} 기술 동향 브리핑, 토픽 {len(ts)}개', week=w["id"])


def render_week_index():
    """/week/ 전체 주차(U1-F3): 주차 / 기간 / 토픽 수 / 발행."""
    rows = "".join(f'<li class="wi"><a class="wi-t" href="{week_path(w)}">{esc(w["label"])}</a><p class="meta">'
                   + meta_line([f'<span class="nb">{esc(w["range"])}</span>', f'토픽 {w["topic_count"]}', *([f'<span class="nb">발행 {pub_text(w["published_at"])}</span>'] if w.get("published_at") else [])])
                   + "</p></li>" for w in C.d["weeks"])
    body = f'<main class="wrap home"><section class="whead"><h1 class="wtitle">전체 주차</h1><p class="meta">발행된 주 {len(C.d["weeks"])}개, 최근 주부터</p></section><ol class="wlist">{rows}</ol></main>'
    return page("전체 주차 - TrendsIT", body, "briefing", "/week/")


def render_404():
    """없는 주소에 서버가 내는 쪽(U3-F-09). 어느 깊이에서 나와도 되게 링크·자원은 절대 경로."""
    w = C.latest
    body = (f'<main class="wrap nf"><h1>없는 페이지</h1><p>주소가 바뀌었거나 아직 만들어지지 않은 쪽</p><ul class="nf-l">'
            f'<li><a href="/">최신 브리핑 {esc(w["label"])}</a></li><li><a href="/week/">전체 주차</a></li><li><a href="/runs/">실행 기록</a></li></ul></main>')
    return page("없는 페이지 - TrendsIT", body, "", "/404.html")


# ---------------------------------------------------------------- 빌드
def build_into(out):
    C.out = out
    css = FONT_CSS + (SRC / "tokens.css").read_text(encoding="utf-8") + (SRC / "trendsit.css").read_text(encoding="utf-8")
    C.css_name = f"trendsit.{hashlib.sha256(css.encode()).hexdigest()[:10]}.css"
    write(f"assets/{C.css_name}", css)
    static = SRC / "static"
    for f in sorted(static.iterdir()):
        if f.is_file():
            shutil.copyfile(f, out / f.name)
    shutil.copytree(static / "fonts", out / "assets" / "fonts")
    slides_src = C.data_dir / "slides"
    for t in C.d["topics"]:
        for s in t["sections"]:
            if s.get("slide"):
                fname = s["slide"]["image"].split("/")[-1]
                src = slides_src / fname
                if not src.is_file():
                    raise BuildError(f"슬라이드 파일 없음: {src}")
                write_bytes(f"assets/slides/{fname}", src.read_bytes())
    for i, w in enumerate(C.d["weeks"]):
        write(f'week/{w["id"]}/index.html', render_week(w, week_path(w)))
        if i == 0:
            write("index.html", render_week(w, "/"))
    for t in C.d["topics"]:
        write(f'topic/{t["id"]}/index.html', render_topic(t))
    write("week/index.html", render_week_index())
    write("404.html", render_404())
    build_runs.render_all(sys.modules[__name__])


def build(data_path, out_path):
    """site.json → out_path. 임시 폴더에 다 만든 뒤 교체한다(C-10): 실패하면 out_path는 그대로."""
    try:
        d = json.loads(pathlib.Path(data_path).read_text(encoding="utf-8"))
        load(d)
    except (OSError, ValueError, BuildError) as e:
        raise BuildError(f"site.json을 읽을 수 없음({data_path}): {e}") from e
    C.data_dir = pathlib.Path(data_path).resolve().parent  # 슬라이드는 --data 파일 옆 slides/(기본값이면 data/slides/, 기존과 같음)
    out = pathlib.Path(out_path).resolve()  # 실행 폴더에서는 site가 작업 폴더로 가는 링크
    out.parent.mkdir(parents=True, exist_ok=True)
    old = out.with_name(out.name + ".old")
    if not out.exists() and old.exists():
        old.rename(out)  # 이전 빌드가 두 rename 사이에 죽어 site/가 없으면 이전 사이트를 되살린다(입력 검증 뒤)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=out.name + ".tmp-", dir=out.parent))
    try:
        build_into(tmp)
        os.chmod(tmp, 0o755)
        shutil.rmtree(old, ignore_errors=True)
        had = out.exists()
        if had:
            out.rename(old)
        try:
            tmp.rename(out)
        except BaseException:
            if had:
                old.rename(out)  # 두 번째 rename이 실패하면 이전 사이트를 되돌린다
            raise
        shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return sum(1 for _ in out.rglob("*.html"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data" / "site.json"))
    ap.add_argument("--out", default=str(ROOT / "site"))
    a = ap.parse_args()
    try:
        n = build(a.data, a.out)
    except Exception as e:  # noqa: BLE001 - 어떤 실패든 종료 1, site/는 그대로
        print(f"빌드 실패: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(f"built {n} html files into {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
