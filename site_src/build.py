# TrendsIT 사이트 빌드(S6a). 실행: uv run python site_src/build.py [--data data/site.json] [--out site] [--base /]
# 입력: trendsit export가 만든 data/site.json / 출력: site/ 전체를 임시 폴더에 만든 뒤 한 번에 교체(실패하면 이전 사이트 그대로).
# 디자인 시스템 v2 "쌓인 종이"(docs/reference/s6_design/DESIGN.md, 2026-12-01 개정)의 마크업. 표준 라이브러리만.
# 공개 쪽 스크립트는 paper.js 하나를 주차 목록·상세 문서에 인라인으로 넣는다(외부 요청 없음, 꺼져도 모든 행이 링크).
# 소개(/about/)는 build_landing.py가 따로 만든다(landing.js·landing.css는 그 쪽에만).
import argparse
import datetime
import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
from types import SimpleNamespace

import build_landing
import build_runs

SRC = pathlib.Path(__file__).resolve().parent
ROOT = SRC.parent
SITE_URL = "https://trendsit.jiseop.com"
DEFAULT_DESC = "AI가 매주 정리하는 개인 기술 브리핑"
CH_ORDER = ["text", "video", "github"]
STATUS_LABELS = {"ok": "정상", "partial": "일부 실패", "failed": "실패", "skipped": "건너뜀", "stopped": "중단", "running": "실행 중"}
TABS = [("briefing", "/", "브리핑"), ("admin", "/admin/", "관리"), ("runs", "/admin/runs/", "실행 기록")]  # 실행 기록 쪽(관리 영역)의 메뉴
# 글꼴: 굵기마다 두 조각(static/fonts, 만드는 법은 fonts_src/subset.sh). core = 사이트에 쓰인 한글 + 라틴·문장부호(먼저 고름),
# rest = 나머지 KS X 1001 한글(core에 없는 글자가 나올 때만 받음). 나중에 선언한 쪽을 먼저 고르므로 rest → core 순서
FONT_CSS = "".join(
    f'@font-face{{font-family:"Pretendard";font-weight:{w};font-display:swap;src:url("fonts/Pretendard-{n}.{part}.woff2") format("woff2"){rng}}}\n'
    for w, n in ((400, "Regular"), (500, "Medium")) for part, rng in (("rest", ";unicode-range:U+AC00-D7A3"), ("core", "")))
SCRIPT = (SRC / "paper.js").read_text(encoding="utf-8")  # 공개 쪽 인라인 스크립트(check.py가 이 파일과 같은지 해시로 본다)
WM = '<a class="wm" href="/" aria-label="trends:IT 홈"><span>trends</span><i>:</i><b>IT</b></a>'
DOT = '<span class="dot" aria-hidden="true"></span>'
FOOT = ('<footer class="foot"><p>trends:IT는 AI가 매주 글·<wbr>영상·<wbr>GitHub 레포를 모아 출처를 달아 정리하는 기술 동향 브리핑입니다.</p></footer>')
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
    """숫자·영문 토큰(20자 이하), 공백 없는 가운뎃점 묶음(16자 이하, 더 길면 가운뎃점 뒤에서만 갈림), 여는 괄호와 뒤 글자를 줄에서 쪼개지지 않게 묶는다.
    이미 이스케이프된 문자열에 적용, 태그 안과 엔티티(&#x27; &quot; &amp; 등)는 건드리지 않음."""
    def rep(m):
        t = m.group(0)
        return t if len(t) > 20 or "&" in t else f'<span class="nb">{t}</span>'

    def grp(m):
        t = m.group(0)
        if len(t) <= 16:  # 좁은 칸(390 머리 타일 약 150px)에 들어가는 길이만 통째로 묶는다
            return f'<span class="nb">{t}</span>'
        return "·<wbr>".join(TOKEN_RE.sub(rep, x) for x in t.split("·"))  # 긴 묶음은 가운뎃점 뒤에서만 줄이 갈리게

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



# ---------------------------------------------------------------- 페이지 틀
def admin_header(active):
    """실행 기록 쪽(/admin/runs/, site_admin)의 메뉴. 공개 화면에는 이 메뉴를 두지 않는다."""
    links = "".join(f'<a href="{h}"{" aria-current=\"page\"" if k == active else ""}>{lb}</a>' for k, h, lb in TABS)
    return f'<header class="wrap ahd" id="top"><nav class="nav" aria-label="관리 메뉴"><a class="wordmark" href="/">TrendsIT</a>{links}</nav></header>'


def page(title, body, active, path, desc=DEFAULT_DESC, week=None, kind=None):
    """kind: 'h' 주차 목록, 'd' 상세(둘 다 paper.js 인라인), 'o' 그 밖의 공개 쪽(전체 주차·404), None = 관리 화면(v1 머리·바닥 그대로)."""
    theme = "#fbf9f3" if kind is None else "#e7e1d4"
    head = (f'<!doctype html>\n<html lang="ko"{f" class=\"{kind}\"" if kind else ""}><head><meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n'
            f"<title>{esc(title)}</title>\n"
            '<link rel="icon" href="/favicon.ico" sizes="any"><link rel="icon" href="/favicon.svg" type="image/svg+xml">\n'
            f'<link rel="apple-touch-icon" href="/apple-touch-icon.png"><meta name="theme-color" content="{theme}">\n'
            '<link rel="manifest" href="/manifest.webmanifest">\n'  # 5단계 알림: 홈 화면 앱(standalone). 서비스워커 등록은 /admin/push/ 화면만
            f'<meta name="description" content="{esc(desc)}">\n'
            '<meta property="og:type" content="website"><meta property="og:site_name" content="TrendsIT">\n'
            f'<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}">\n'
            f'<meta property="og:url" content="{SITE_URL}{esc(path)}"><meta property="og:image" content="{SITE_URL}/og-image.png">\n'
            '<meta name="twitter:card" content="summary_large_image">\n'
            f'<link rel="stylesheet" href="/assets/{C.css_name}">\n</head>')
    if kind is None:
        return head + f'<body class="adm">{admin_header(active)}{body}<footer class="wrap afoot meta"><p>TrendsIT, {DEFAULT_DESC}</p></footer></body></html>\n'
    script = f"<script>{SCRIPT}</script>" if kind in ("h", "d") else ""
    return head + f"<body>{body}{script}</body></html>\n"


def write(rel, content):
    if C.base != "/" and rel.endswith(".html"):  # 하위 경로 미리보기(--base): 루트 절대 경로(href="/…", src="/…")만 바꾼다
        content = re.sub(r'((?:href|src)=")/(?!/)', lambda m: m[1] + C.base, content)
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
    return (f'<span class="cite" id="c-{k}"><a class="ref" href="#src-{esc(sid)}" aria-label="출처 {n}" aria-describedby="tip-{k}"><span>{n}</span></a>'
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
    return f'<p class="dp">{with_end(p["text"], cites(t, p["refs"], ctr) + chk_mark(chk, p["refs"]))}</p>'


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


EVIDENCE_ID_RE = re.compile(r"\s*\[\s*(?:it|og|vd|rp|sl):[\w./#@:-]+(?:\s*,\s*(?:it|og|vd|rp|sl):[\w./#@:-]+)*\s*\]"
                            r"|\s*(?<![\w/])(?:it|og|vd|rp|sl):\d[\w./#@:-]*")  # 괄호 없이 쓴 id도(W46 표 메모 'AI타임스 it:3167')


def noid(s):
    """공개 글자 칸(도식 설명·표 메모·표 칸)의 내부 근거 id를 지운다."""
    return EVIDENCE_ID_RE.sub("", str(s or "")).strip()


def ctx_p(g):
    """도식 설명 끝의 내부 근거 id([it:8#q2] 등)는 공개 화면에 내지 않는다."""
    ctx = noid(g.get("context"))
    return f'<p class="dg-c">{rich(ctx)}</p>' if ctx else ""


NUM_CELL_RE = re.compile(r"[~≈<>±+\-]?\s?[$]?\d[\d.,]*\s?(?:%|%p|배|x|×|[KMBTkmb]|ms|초|분|시간|개|건|명|달러|원|점)?")


def table_html(t, g, ctr):
    """모바일은 글자 칸 줄바꿈(U2-03), 숫자만인 칸은 nowrap·오른쪽 정렬, 2열 표는 PC에서 폭을 줄임(U2-15), 메모 뒤 출처 번호(U2-04)."""
    heads = "".join(f"<th>{esc(c)}</th>" for c in g["columns"])
    td = lambda c: f'<td class="num">{esc(c)}</td>' if NUM_CELL_RE.fullmatch(str(c).strip()) else f"<td>{rich(noid(c))}</td>"  # noqa: E731
    rows = "".join(f'<tr><th scope="row">{rich(noid(row[0]))}</th>' + "".join(td(c) for c in row[1:]) + "</tr>" for row in g["rows"])
    src = cites(t, g.get("refs") or [], ctr)
    note = SEP.join(x for x in (esc(noid(g.get("note"))), f"출처 {src}" if src else "") if x)
    note = f'<p class="dg-s">{note}</p>' if note else ""
    return (f'<figure class="dg dg-table"><figcaption class="dg-t">{title_html(g["title"])}</figcaption>'
            f'<div class="cmpt-wrap"><table class="cmpt{" n2" if len(g["columns"]) == 2 else ""}"><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table></div>{note}</figure>')


def tile_html(x, t, ctr):
    """수치 한 줄: 값 | 라벨(끝에 인용) + 보조 글. 종이 위에 1px 선으로만 나눈다."""
    note = f'<span class="fig-s">{title_html(x["note"])}</span>' if x.get("note") else ""
    return f'<div class="fig"><dt class="fig-v num">{rich(x["value"])}</dt><dd class="fig-l">{with_end(x["label"], cites(t, x["refs"], ctr))}{note}</dd></div>'


def tiles_wrap_html(items, t, ctr):
    return f'<dl class="figs n{len(items)}">' + "".join(tile_html(x, t, ctr) for x in items) + "</dl>"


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
    time_link = f'<a href="{esc(url)}&amp;t={sl["sec"]}s" rel="noopener">{time_text}</a>' if url and link(url) else time_text
    cap = DOT.join([time_link, *cap_parts])
    img = f'/assets/slides/{esc(sl["image"].split("/")[-1])}'
    return (f'<figure class="simg"><a class="simg-zoom" href="{img}"><img src="{img}" width="960" height="540" '
            f'loading="lazy" alt="슬라이드: {esc(sl.get("title") or "")}"></a><figcaption>{cap}</figcaption></figure>')


def video_secs_html(s, video_url):
    """절 끝의 영상 구간: 유튜브 그 시점으로 가는 둥근 쪽지. 라벨은 span 하나로 감싼다(006-B1-1). 슬라이드 구간은 라벨을 굵게."""
    secs = s.get("video_secs") or []
    if not secs or not video_url:
        return ""
    return '<p class="vs"><span class="vs-k">영상</span>' + "".join(
        f'<a class="vs-a{" sl" if m.get("slide") else ""}" href="{esc(video_url)}&amp;t={m["sec"]}s" rel="noopener" '
        f'aria-label="영상 {mmss(m["sec"])} {esc(plain(m.get("label", "")))}, 유튜브에서 열기"><span class="num">{mmss(m["sec"])}</span><span>{rich(m.get("label", ""))}</span></a>'
        for m in secs) + "</p>"


# ---------------------------------------------------------------- 상세(종이 한 장)
def chain(t):
    """지난 흐름: relation.topic_id를 끝까지 따라간 토픽들(오래된 것부터, 마지막이 t). 대상이 사이트에 없으면 거기서 멈춘다."""
    c, seen = [t], {t["id"]}
    while (r := c[-1].get("relation", {})).get("type") == "follow_up" and r.get("topic_id") in C.topics and r["topic_id"] not in seen:
        c.append(C.topics[r["topic_id"]])
        seen.add(r["topic_id"])
    return c[::-1]


def follow_html(t):
    """지난 흐름(접힘, U1-F5·U2-17): 주차와 제목 한 줄씩, 지난 토픽은 그 상세로 가는 링크. 이어진 토픽이 없으면 빈 글자."""
    c = chain(t)
    if len(c) < 2:
        return ""
    rail = "".join(f'<li{" class=\"on\"" if x is t else ""}><span class="fw num">{esc(C.weeks[x["week"]]["label"])}</span>'
                   + ('<span class="ft">이번 토픽</span>' if x is t else f'<a class="ft" href="{topic_path(x)}">{title_html(x["title"])}</a>') + "</li>" for x in c)
    return (f'<details class="follow"><summary><span>지난 흐름</span><span class="follow-k">{esc(C.weeks[c[0]["week"]]["label"])}부터 {len(c) - 1}번 이어짐</span>'
            f'<span class="chev" aria-hidden="true"></span></summary><ol class="rail">{rail}</ol></details>')


def topic_meta(t):
    """상세 머리 한 줄: 사이트들 · 날짜(셋까지는 나열, 넘으면 첫날–끝날). 읽는 시간·확인 필요 개수는 공개 쪽에 없다(2026-11-30 (b))."""
    sites = ", ".join(esc(x) for x in dict.fromkeys(s["site"] for s in sorted(t["sources"], key=lambda s: C.nums[s["id"]]) if s.get("site")))
    days = sorted({s["date"][:10] for s in t["sources"] if s.get("date")})
    when = "·".join(md(d) for d in days) if len(days) <= 3 else f"{md(days[0])}–{md(days[-1])}"
    return f'<p class="t-m">{DOT.join(x for x in (sites, f"<span class=\"num nb\">{when}</span>" if days else "") if x)}</p>'


def chk_mark(loc, refs=()):
    """지적된 단락·절 제목·요약·제목 끝의 '원문과 다를 수 있음'(2026-11-30 (b)). loc이 공개 표시 위치(t.checks)일 때만.
    누르면 그 단락의 첫 출처(없으면 출처 목록)로."""
    if not loc or loc not in C.chk_locs:
        return ""
    sid = next((r for r in sorted((r for r in refs if r in C.srcs), key=C.nums.get)), None)
    return f' <a class="chk" href="#{f"src-{esc(sid)}" if sid else "h-src"}">원문과 다를 수 있음</a>'


def mmss(sec):
    m, s = divmod(int(sec), 60)
    return f"{m}:{s:02d}"


def video_timeline_html(s):
    """영상 출처 아래 전체 구간(5.8, 접힘). 슬라이드 구간은 '(슬라이드)'와 굵게. 칸이 없으면 빈 글자."""
    marks = s.get("timeline") or []
    if not marks or not link(s.get("url")):
        return ""
    rows = "".join(f'<li><a class="vt{" sl" if m.get("slide") else ""}" href="{esc(s["url"])}&amp;t={m["sec"]}s" rel="noopener"><span class="num">{mmss(m["sec"])}</span>'
                   f'<span>{rich(m.get("label", ""))}{" <span class=\"nb\">(슬라이드)</span>" if m.get("slide") else ""}</span></a></li>' for m in marks)
    return (f'<details class="vtl"><summary><span>영상 전체 구간 <span class="num">{len(marks)}</span> (유튜브에서 열림)</span>'
            f'<span class="chev" aria-hidden="true"></span></summary><ol aria-label="영상 타임라인">{rows}</ol></details>')


def source_list(t):
    """화면 번호 순 한 목록(QA-11): 번호 | 제목 링크, 채널 · 사이트 · 날짜, (원본), (영상 전체 구간)."""
    items = ""
    for s in sorted(t["sources"], key=lambda s: C.nums[s["id"]]):
        title = title_html(s.get("title") or s["id"])
        anchor = f'<a class="src-t" href="{esc(s["url"])}" rel="noopener">{title}</a>' if link(s.get("url")) else f'<span class="src-t">{title}</span>'
        meta = DOT.join(f"<span>{esc(x)}</span>" for x in (C.chl[s["channel"]], s.get("site"), md(s.get("date"))) if x)
        origin = ""
        if link(s.get("origin")):
            origin = f'<p class="src-o">원본 <a href="{esc(s["origin"])}" rel="noopener">{esc(re.match(r"https?://([^/?#]+)", s["origin"])[1])}</a></p>'  # 글자는 사이트 이름만(긴 경로가 좁은 칸에서 아무 데서나 갈림)
        tl = video_timeline_html(s) if s["channel"] == "video" else ""
        items += (f'<li class="src" id="src-{esc(s["id"])}"><span class="src-n">{C.nums[s["id"]]}</span><div class="src-b">{anchor}'
                  f'<p class="src-m">{meta}</p>{origin}{tl}</div></li>')
    return f'<div class="side-b"><h2 class="side-h" id="h-src">출처 <span class="num">{len(t["sources"])}</span></h2><ol class="srcs">{items}</ol></div>'


def video_url_of(t):
    return next((s["url"] for s in t["sources"] if s["channel"] == "video" and link(s.get("url"))), None)


def section_html(t, s, idx, video_url, ctr):
    paras = s["paragraphs"]
    first = [r for p in paras for r in p["refs"]]
    inner = para_html(t, paras[0], ctr, f"sections[{idx}].paragraphs[0]") if paras else ""
    inner += visual_html(t, s, ctr)
    inner += "".join(para_html(t, p, ctr, f"sections[{idx}].paragraphs[{j}]") for j, p in enumerate(paras[1:], 1))
    inner += slide_html(s, video_url) + video_secs_html(s, video_url)
    return (f'<section class="sec" id="sec-{idx}" aria-labelledby="h{idx}"><h2 class="sec-t" id="h{idx}">{title_html(s["heading"])}'
            f'{chk_mark(f"sections[{idx}].heading", first)}</h2>{inner}</section>')


def topic_pn(t, w):
    """같은 주 이전·다음 토픽(종이 아래 책상 위의 다음 장들). #p·#n은 문서 간 전환이 '옆 장'으로 움직이게 하는 표시."""
    ids = w["topic_ids"]
    i = ids.index(t["id"])

    def one(tid, cls, k, mark):
        if not tid:
            return '<span class="pn none" aria-hidden="true"></span>'
        x = C.topics[tid]
        return f'<a class="pn {cls}" href="{topic_path(x)}#{mark}"><span class="pn-k">{k}</span><span class="pn-t">{title_html(x["title"])}</span></a>'
    return ('<nav class="next" aria-label="이어서 읽기">' + one(ids[i - 1] if i else None, "pn-prev", "이전", "p")
            + one(ids[i + 1] if i + 1 < len(ids) else None, "pn-next", "다음", "n") + "</nav>")


def render_topic(t):
    C.srcs = {s["id"]: s for s in t["sources"]}
    C.nums = src_order(t)
    C.chk_locs, C.hl_seen = set(t.get("checks") or []), set()  # 공개 표시 위치, 이 쪽에서 이미 형광을 칠한 구절
    ctr = iter(range(1, 10**6))
    w = C.weeks[t["week"]]
    n, i = len(w["topic_ids"]), w["topic_ids"].index(t["id"]) + 1
    video_url = video_url_of(t)
    back = f'{week_path(w)}#r-{t["id"]}'
    head = (f'<div class="paper-head"><h1 class="t-t" id="tt" tabindex="-1">{title_html(t["title"])}{chk_mark("title")}</h1>'
            f'<p class="t-s">{rich(t["summary"])}{chk_mark("summary")}</p>{topic_meta(t)}'
            + ('<p class="unchk">근거 대조를 마치지 못한 글. 출처 원문과 함께 읽기</p>' if t.get("critic_failed") else "") + "</div>")
    tiles = f'<h2 class="side-h">핵심 수치</h2>{tiles_wrap_html(t["head_tiles"], t, ctr)}' if t.get("head_tiles") else ""  # 문서 순서(형광 첫 번째·인용 id)
    side_a = f'<div class="side-a">{tiles}{follow}</div>' if (follow := follow_html(t)) or tiles else ""
    secs = "".join(section_html(t, s, j, video_url, ctr) for j, s in enumerate(t["sections"]))
    body = (
        '<span class="vt-a" id="n"></span><span class="vt-a" id="p"></span>'
        f'<header class="top"><div class="top-in"><a class="back" href="{back}"><span class="arr" aria-hidden="true"></span>{esc(w["label"])}</a></div></header>'
        '<main class="desk topic-desk"><div class="under" aria-hidden="true"><i></i><i></i></div><article class="paper">'
        f'<div class="pbar"><span class="pos num" aria-label="토픽 {n}개 중 {i}번째">{i} / {n}</span><a class="grip" href="{back}" tabindex="-1" aria-hidden="true"></a>'
        f'<a class="x" href="{back}"><span class="x-i" aria-hidden="true"></span><span class="x-t">닫기</span></a></div>'
        f'{head}<aside class="paper-side" aria-label="핵심 수치와 출처">{side_a}{source_list(t)}</aside><div class="paper-body">{secs}</div></article>'
        f'{topic_pn(t, w)}</main>{FOOT}')
    C.hl_seen = None
    return page(f'{plain(t["title"])} - trends:IT', body, "briefing", topic_path(t), plain(t["summary"])[:120], week=t["week"], kind="d")


# ---------------------------------------------------------------- 주차 목록(홈)
REPO_SIGNALS = {"trending": None, "release": "이번 주 새 릴리스"}  # 화면 표시 이름(U1-F11): 트렌딩은 목록 자체라 표시 안 함


def first_sentence(s):
    """목록 행의 요약: 요약의 첫 문장(두 줄 고정, 넘치면 말줄임). 전문은 종이에."""
    m = re.match(r"(.+?다\.)\s", plain(s))
    return m[1] if m else plain(s)


def topic_row(t):
    return (f'<li id="r-{esc(t["id"])}"><a class="row" href="{topic_path(t)}"><span class="row-t">{title_html(t["title"])}</span>'
            f'<span class="row-s">{title_html(first_sentence(t["summary"]))}</span></a></li>')


def repo_row(r):
    """행 전체가 레포 링크: 이름 | 이번 주 별, 한 줄 설명, (신호 글자). 이름은 / - 뒤에서 줄이 갈린다."""
    name = "<wbr>".join(esc(x) for x in re.split(r"(?<=[/-])", r["name"]))
    stars = f'<span class="rp-v num">{esc(r["stars_7d"])}<span class="u"> 이번 주 별</span></span>' if r.get("stars_7d") else ""
    label = REPO_SIGNALS.get(r.get("signal"), C.signals.get(r.get("signal"), r.get("signal")))
    inner = (f'<span class="rp-n">{name}</span>{stars}' + (f'<span class="rp-s">{rich(r["what"])}</span>' if r.get("what") else "")
             + (f'<span class="rp-g">{esc(label)}</span>' if label else ""))
    return f'<li><a class="row rp" href="{esc(r["url"])}" rel="noopener">{inner}</a></li>' if link(r.get("url")) else f'<li><div class="row rp">{inner}</div></li>'


def pub_text(ts):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", ts or "")
    return f"{md(m[1])}({build_runs.WEEKDAY[datetime.date.fromisoformat(m[1]).weekday()]}) 발행" if m else ""


def weeks_sheet(w):
    """지난 주차 바텀시트(popover, 스크립트 없이 열림·닫힘). 지금 보는 주는 글자, 나머지는 그 주 목록으로 가는 링크."""
    def row(x):
        inner = f'<span class="w">{esc(x["label"])}</span><span class="r num">{esc(x["range"])}</span>'
        if x is w:
            return f'<li><span class="wk-cur" aria-current="page">{inner}<span class="now">지금 보는 주</span></span></li>'
        return f'<li><a href="{week_path(x)}">{inner}</a></li>'
    return ('<div class="sheet" id="weeks" popover aria-labelledby="weeks-h"><div class="sheet-h"><h2 id="weeks-h">주차</h2>'
            '<button class="sheet-x" type="button" popovertarget="weeks" popovertargetaction="hide" aria-label="닫기"><span class="x-i" aria-hidden="true"></span></button></div>'
            f'<ol class="wks">{"".join(row(x) for x in C.d["weeks"])}</ol></div>')


def render_week(w, path):
    ts = [C.topics[i] for i in w["topic_ids"]]
    repos = [r for r in C.d["repos"] if r["week"] == w["id"]]
    topics_body = f'<ol class="rows">{"".join(topic_row(t) for t in ts)}</ol>' if ts else '<p class="empty">이 주에 발행한 토픽 없음</p>'
    if repos:
        note = '<p class="board-note">주간 기록이 없어 월간 목록으로 대신한다</p>' if w.get("trending_approx") else ""
        repo_body = f'{note}<ol class="rows">{"".join(repo_row(r) for r in repos)}</ol>'
    else:
        repo_body = '<p class="empty">이 주는 트렌딩 기록이 없다</p>'
    older = C.d["weeks"].index(w) + 1 < len(C.d["weeks"])
    wk_m = DOT.join(x for x in (f'<span class="num">{esc(w["range"].replace(" ~ ", "–"))}</span>', pub_text(w.get("published_at"))) if x)
    body = (
        f'<div class="list" id="list"><header class="top"><div class="top-in">{WM}'
        f'<span class="top-r"><a class="intro" href="/about/">소개</a><button class="wk-b" type="button" popovertarget="weeks">{"지난 주차" if older else "다른 주차"}</button></span></div></header>'
        f'<main class="desk home-desk" data-week="{week_path(w)[1:]}"><div class="wk"><h1 class="wk-t">{esc(w["label"])}</h1><p class="wk-m">{wk_m}</p></div>'
        f'<nav class="tabs" aria-label="이번 주 보기"><a class="tab t-topics" href="#topics">토픽 <span class="num">{len(ts)}</span></a>'
        f'<a class="tab t-repos" href="#repos">트렌딩 레포 <span class="num">{len(repos)}</span></a></nav>'
        f'<section class="board panel" id="topics" aria-label="이번 주 토픽 {len(ts)}개"><h2 class="board-h">토픽 <span class="num">{len(ts)}</span>'
        f'<span class="board-k">여러 출처에서 추린 이번 주</span></h2>{topics_body}</section>'
        f'<section class="board panel side" id="repos" aria-label="트렌딩 레포"><h2 class="board-h">트렌딩 레포 <span class="num">{len(repos)}</span>'
        f'<span class="board-k">이번 주 받은 별</span></h2>{repo_body}</section></main>{FOOT}</div>{weeks_sheet(w)}')
    return page(f'{w["label"]} - trends:IT', body, "briefing", path, f'{w["label"]} 기술 동향 브리핑, 토픽 {len(ts)}개', week=w["id"], kind="h")


def plain_page(title, sub, rows, path, desc=DEFAULT_DESC):
    """전체 주차·없는 쪽: 머리 + 판 하나(행은 링크)."""
    items = "".join(f'<li><a class="row" href="{h}"><span class="row-t">{t}</span><span class="row-s">{s}</span></a></li>' for h, t, s in rows)
    body = (f'<header class="top"><div class="top-in">{WM}</div></header><main class="desk plain"><div class="wk"><h1 class="wk-t">{esc(title)}</h1>'
            f'<p class="wk-m">{sub}</p></div><section class="board"><ol class="rows">{items}</ol></section></main>{FOOT}')
    return page(f"{title} - trends:IT", body, "", path, desc, kind="o")


def render_week_index():
    """/week/ 전체 주차(U1-F3): 주차 / 기간 · 토픽 수 · 발행."""
    rows = [(week_path(w), esc(w["label"]), DOT.join(x for x in (f'<span class="num">{esc(w["range"])}</span>', f'토픽 {w["topic_count"]}',
                                                                  pub_text(w.get("published_at"))) if x)) for w in C.d["weeks"]]
    return plain_page("전체 주차", f'발행된 주 {len(C.d["weeks"])}개, 최근 주부터', rows, "/week/")


def render_404():
    """없는 주소에 서버가 내는 쪽(U3-F-09). 어느 깊이에서 나와도 되게 링크·자원은 절대 경로."""
    rows = [("/", "최신 브리핑", esc(C.latest["label"])), ("/week/", "전체 주차", f'발행된 주 {len(C.d["weeks"])}개')]
    return plain_page("없는 페이지", "주소가 바뀌었거나 아직 만들어지지 않은 쪽", rows, "/404.html")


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
    build_landing.render(sys.modules[__name__])  # 소개(/about/): 기본 주소 /는 최신 주차 목록 그대로
    for old in MOVED:  # 옛 관리 주소(소스·키워드·실행 기록)는 공개 사이트에서 /로 보낸다(12/1, 관리 영역으로 옮김)
        write(f"{old}/index.html", render_moved(old))


MOVED = ("sources", "keywords", "runs")


def render_moved(old):
    html = plain_page("옮긴 주소", "브리핑 목록으로 이동", [("/", "최신 브리핑", esc(C.latest["label"]))], f"/{old}/")
    return html.replace("</head>", '<meta http-equiv="refresh" content="0; url=/">\n</head>', 1)


def build_admin(out):
    """실행 기록 쪽(/admin/runs/)을 관리 영역 폴더(site_admin)에. 공개 사이트와 같은 site.json, 같은 CSS 이름(공개 /assets/를 씀)."""
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=out.name + ".tmp-", dir=out.parent))
    keep_out, keep_base = C.out, C.base
    try:
        C.out, C.base = tmp, "/"
        build_runs.render_all(sys.modules[__name__])
        os.chmod(tmp, 0o755)
        old = out.with_name(out.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        if out.exists():
            out.rename(old)
        tmp.rename(out)
        shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    finally:
        C.out, C.base = keep_out, keep_base


def build(data_path, out_path, base="/"):
    """site.json → out_path. 임시 폴더에 다 만든 뒤 교체한다(C-10): 실패하면 out_path는 그대로.
    base: 사이트를 둘 경로(기본 /). 하위 경로 미리보기(/preview/x/)면 루트 절대 링크를 그 아래로 바꾼다."""
    if not re.fullmatch(r"/(?:[\w.-]+/)*", base):
        raise BuildError(f"--base는 /로 시작하고 /로 끝나는 경로: {base}")
    C.base = base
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
    if base == "/":  # 관리 영역 실행 기록: site 옆 site_admin/ (미리보기 빌드는 만들지 않음)
        build_admin(pathlib.Path(out_path).parent / "site_admin")
    return sum(1 for _ in out.rglob("*.html"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data" / "site.json"))
    ap.add_argument("--out", default=str(ROOT / "site"))
    ap.add_argument("--base", default="/", help="사이트를 둘 경로(미리보기용, 기본 /)")
    a = ap.parse_args()
    try:
        n = build(a.data, a.out, a.base)
    except Exception as e:  # noqa: BLE001 - 어떤 실패든 종료 1, site/는 그대로
        print(f"빌드 실패: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(f"built {n} html files into {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
