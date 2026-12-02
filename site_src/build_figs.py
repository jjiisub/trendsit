# 상세 본문의 그림(2026-12-02 본문 가독성 개선, 시안 R: detail-design/정리.md). build.py가 부른다.
# 1단계(빌드만, 모든 토픽): 막대는 값 순서 한 줄(이름 | 막대 | 값), 사건 흐름은 날짜 간격에 비례한 세로 타임라인,
#   수치(%) 두 열 표는 전후 점, 영상 구간은 한 줄 글자·이미 나온 구간은 다시 안 냄, 그림 출처 줄에 매체 이름(출처 2개 이상).
# 2단계(site.json의 선택 칸, 없으면 1단계와 바이트까지 같음): topic.glance(핵심 수치 뒤쪽 줄로), section.figures(유형 8개).
# 값은 원문 표기 그대로 찍고, 숫자는 막대 길이·점 자리 계산에만 읽는다(num). 색은 토큰 변수만(CSS trendsit.css).
import datetime
import re

B = None  # build 모듈(build.py가 넣는다: 순환 import 대신)
KINDS = ("compare", "funnel", "share", "scale", "rank", "change", "date", "facts")
PCT_RE = re.compile(r"[~≈]?\d[\d.,]*\s?%")


# ---------------------------------------------------------------- 숫자 읽기(위치 계산용, 화면에 찍지 않음)
def num(s):
    """'62.5%' → 62.5, '5만3100건' → 53100, '1.2만' → 12000, '$3' → 3, '1,318' → 1318. 숫자가 없으면 0."""
    s = str(s).replace(",", "")
    m = re.search(r"(\d+)만(\d+)", s)
    if m:
        return int(m[1]) * 10000 + int(m[2])
    m = re.search(r"(\d+(?:\.\d+)?)\s*만", s)
    if m:
        return float(m[1]) * 10000
    m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
    return float(m[0]) if m else 0.0


def pct(x, lo, hi):
    return max(0.0, min(100.0, (x - lo) / (hi - lo) * 100 if hi != lo else 0))


def is_pct(vals):
    return bool(vals) and all(PCT_RE.fullmatch(str(v).strip()) for v in vals)


# ---------------------------------------------------------------- 출처 줄
def src_line(t, refs, ctr, note=""):
    """그림 아래 한 줄: (메모 /) 출처 [n] 매체 이름. 매체 이름은 토픽 출처가 2개 이상일 때만(번호 → 목록 대조를 줄임)."""
    refs = [r for r in refs or [] if r in B.C.srcs]
    c = B.cites(t, refs, ctr)
    if c and len(t["sources"]) > 1:
        names = ", ".join(dict.fromkeys(B.C.srcs[r]["site"] for r in sorted(refs, key=B.C.nums.get) if B.C.srcs[r].get("site")))
        c += f' <span class="dg-sn">{B.esc(names)}</span>' if names else ""
    body = B.SEP.join(x for x in (note, f"출처 {c}" if c else "") if x)
    return f'<p class="dg-s">{body}</p>' if body else ""


def cap(title, note=""):
    note = B.noid(note)
    return f'<figcaption class="dg-t">{B.title_html(title)}</figcaption>' + (f'<p class="dg-c">{B.rich(note)}</p>' if note else "")


# ---------------------------------------------------------------- 1단계: 기존 도식을 다시 그림
def paired(items):
    """기준(baseline)이 짝의 앞자리마다 있는 막대(3월 → 10월 같은 전후 쌍)는 순서가 뜻이라 정렬하지 않는다."""
    return len(items) % 2 == 0 and [i for i, x in enumerate(items) if x.get("baseline")] == list(range(0, len(items), 2))


def rank_rows(rows):
    """rows: [(label_html, value_text, number, em, base)] → 한 줄 막대(이름 | 막대 | 값). 길이는 절댓값 최대 대비."""
    mx = max((abs(v) for _, _, v, _, _ in rows), default=0) or 1
    return '<ol class="fg-rks">' + "".join(
        f'<li class="fg-rk{" em" if em else ""}{" base" if base else ""}"><span class="fg-rk-l">{lab}</span>'
        f'<span class="fg-rk-b"><i style="width:{max(1.5, abs(v) / mx * 100):.1f}%"></i></span><span class="fg-rk-v num">{B.esc(txt)}</span></li>'
        for lab, txt, v, em, base in rows) + "</ol>"


def bars_html(t, g, ctr):
    """막대: 값 큰 순서(같으면 원래 순서), 전후 쌍은 원래 순서. 강조 = 올리브, 기준 = 옅은 막대."""
    items = list(g["items"])
    if not paired(items):
        items.sort(key=lambda i: -num(i["value"]))
    rows = [(B.esc(i["label"]), B.bar_value(i, g.get("unit") or ""), num(i["value"]), i.get("emphasis"), i.get("baseline")) for i in items]
    return (f'<figure class="dg dg-bars">{cap(g["title"])}{B.ctx_p(g)}{rank_rows(rows)}'
            f'{src_line(t, [g.get("ref")] if g.get("ref") else [], ctr)}</figure>')


def date_of(f):
    """figures의 date 한 줄: rows[0].values[0]이 YYYY-MM-DD면 그 날, 아니면 None(그리지 않음)."""
    try:
        return f["rows"][0]["label"] and day(f["rows"][0]["values"][0])
    except (KeyError, IndexError, TypeError):
        return None


def day(s):
    try:
        return datetime.date.fromisoformat(str(s)[:10])
    except (ValueError, TypeError):
        return None


def events_html(t, g, ctr, extra=()):
    """사건 흐름 → 세로 타임라인. 점 사이 간격 = 날짜 간격에 비례(전체 기간 대비, 상한 60px). extra = 문장 속 날짜(빈 점, figures의 date)."""
    items = [dict(it, ghost=False) for it in g["items"]]
    items += [dict(date=f["rows"][0]["values"][0], text=f["rows"][0]["label"], refs=f.get("refs") or [], ghost=True) for f in extra]
    days = [day(i["date"]) for i in items]
    ok = bool(items) and all(days)
    if ok:
        items, days = map(list, zip(*sorted(zip(items, days, strict=True), key=lambda p: (p[1], p[0]["ghost"])), strict=True))
    span = max(1, (days[-1] - days[0]).days) if ok and items else 1
    rows = ""
    for k, i in enumerate(items):
        gap = (days[k] - days[k - 1]).days if ok and k else 0
        h = min(60, round(4 + gap / span * 56)) if gap else 0
        if i["ghost"]:
            tail = " " + B.cites(t, i["refs"], ctr)
        elif i.get("ref") in B.C.srcs:
            tail = " " + B.cite(t, i["ref"], ctr)
        else:
            tail = ' <span class="ev-prev">지난 토픽</span>' if i.get("topic_id") else ""
        rows += (f'<li class="fg-tl{" ghost" if i["ghost"] else ""}" style="--gap:{h}px"><span class="fg-tl-d num">{B.md(i["date"])}</span>'
                 f'<span class="ev-t">{B.rich(i["text"])}{tail.rstrip()}</span></li>')
    return (f'<figure class="dg dg-events">{cap(g["title"])}{B.ctx_p(g)}<ol class="fg-tls">{rows}</ol>'
            '<p class="dg-s">출처는 항목마다 번호로, 점 간격은 날짜 간격에 비례</p></figure>')


def table_html(t, g, ctr):
    """수치(%) 열이 정확히 둘인 표 → 전후 점(0~100%). 나머지 글자 열은 행 아래 메모(열 이름: 값). 아니면 원래 표."""
    cols, rows = g["columns"], g["rows"]
    numc = [k for k in range(1, len(cols)) if is_pct([r[k] for r in rows])]
    if len(numc) != 2 or not rows:
        return B.table_html(t, g, ctr)
    a, b = numc
    body = ""
    for r in rows:
        x, y = pct(num(r[a]), 0, 100), pct(num(r[b]), 0, 100)
        lo, hi = sorted((x, y))
        rest = B.SEP.join(f"{B.esc(cols[k])}: {B.rich(B.noid(r[k]))}" for k in range(1, len(cols)) if k not in numc and B.noid(r[k]))
        body += (f'<li class="fg-db"><span class="fg-db-l">{B.rich(B.noid(r[0]))}</span><span class="fg-db-t"><i class="fg-db-ln" style="left:{lo:.1f}%;width:{hi - lo:.1f}%"></i>'
                 f'<i class="fg-db-a" style="left:{x:.1f}%"></i><i class="fg-db-b" style="left:{y:.1f}%"></i></span>'
                 f'<span class="fg-db-v num"><i class="fg-kd a"></i>{B.esc(r[a])} <i class="fg-kd b"></i>{B.esc(r[b])}</span>'
                 + (f'<span class="fg-db-n">{rest}</span>' if rest else "") + "</li>")
    key = f'<p class="fg-key"><span><i class="fg-kd a"></i>{B.esc(cols[a])}</span><span><i class="fg-kd b"></i>{B.esc(cols[b])}</span></p>'
    return (f'<figure class="dg dg-db">{cap(g["title"])}{key}<ol class="fg-dbs">{body}{AX_ROW}</ol>'
            f'{src_line(t, g.get("refs"), ctr, B.esc(B.noid(g.get("note"))))}</figure>')


def visual_html(t, sec, ctr):
    v = sec.get("visual")
    if not v:
        return ""
    if v["type"] == "bars":
        return bars_html(t, v, ctr)
    if v["type"] == "table":
        return table_html(t, v, ctr)
    if v["type"] == "tiles":
        return f'<figure class="dg dg-tiles">{B.tiles_wrap_html(v["items"], t, ctr)}</figure>'
    if v["type"] == "events":
        return events_html(t, v, ctr, [f for f in sec.get("figures") or [] if f.get("kind") == "date" and date_of(f)])
    return ""


def video_secs_html(s, video_url, seen):
    """절 끝의 영상 구간: '영상' + 시각·라벨 글자 한 줄(줄이 바뀌어도 라벨 열에 맞춤). 이 쪽에서 이미 나온 구간(seen)은 다시 내지 않는다."""
    secs = [m for m in s.get("video_secs") or [] if m["sec"] not in seen]
    seen.update(m["sec"] for m in secs)
    if not secs or not video_url:
        return ""
    return '<p class="vs"><span class="vs-k">영상</span><span class="vs-l">' + "".join(
        f'<a class="vs-a{" sl" if m.get("slide") else ""}" href="{B.esc(video_url)}&amp;t={m["sec"]}s" rel="noopener" '
        f'aria-label="영상 {B.mmss(m["sec"])} {B.esc(B.plain(m.get("label", "")))}, 유튜브에서 열기"><span class="num">{B.mmss(m["sec"])}</span><span>{B.rich(m.get("label", ""))}</span></a>'
        for m in secs) + "</span></p>"


def tile_order(t):
    """머리 핵심 수치: 값이 요약의 ==형광== 안에 있는 것을 앞으로(나머지는 원래 순서)."""
    hl = " ".join(re.findall(r"==(.+?)==", t.get("summary") or ""))

    def hit(x):
        v = B.plain(x.get("value", "")).strip().lstrip("~")
        return bool(v) and v in hl
    return sorted(t.get("head_tiles") or [], key=lambda x: not hit(x))


def head_lines(t):
    """머리 핵심 수치 줄(2026-12-02): head_tiles(요약 형광 값 먼저) 뒤에 site.json glance 줄을 같은 모양(값 · 라벨 · 근거)으로 잇는다.
    glance는 옛 데이터 호환(11월 4주차 7편). 새 글은 '한눈에'를 합친 head_tiles 한 칸(최대 5줄)만 갖는다.
    '한눈에'는 따로 그리지 않는다(값 + 설명이라 핵심 수치와 같은 종류). 값이 이미 핵심 수치에 있는 줄은 빼고 합쳐 5줄까지."""
    key = lambda v: re.sub(r"\s+", "", B.plain(v)).lstrip("~")  # noqa: E731
    out = tile_order(t)
    seen = {key(x.get("value", "")) for x in out}
    for g in t.get("glance") or []:
        if g.get("lead") and g.get("text") and key(g["lead"]) not in seen:
            seen.add(key(g["lead"]))
            out.append({"value": g["lead"], "label": g["text"], "refs": g.get("refs") or []})
    return out[:5]


# ---------------------------------------------------------------- 2단계: 절 그림(figures)
def fig_compare(f):
    cols, rows = f["cols"], f["rows"]
    mx = []
    for k in range(len(cols)):
        vals = [r["values"][k] for r in rows]
        mx.append(100 if is_pct(vals) else max(abs(num(v)) for v in vals) or 1)
    head = "<span></span>" + "".join(f'<span class="fg-cp-h">{B.esc(c)}</span>' for c in cols)
    body = "".join(f'<div class="fg-cp-r{" em" if r.get("em") else ""}"><span class="fg-cp-l">{B.title_html(r["label"])}</span>' + "".join(
        f'<span class="fg-cp-c"><span class="num">{B.esc(v)}</span><span class="fg-cp-b"><i style="width:{min(100, max(1.5, abs(num(v)) / mx[k] * 100)):.1f}%"></i></span></span>'
        for k, v in enumerate(r["values"][:len(cols)])) + "</div>" for r in rows)
    return f'<div class="fg-cp" style="--n:{len(cols)}"><div class="fg-cp-r fg-cp-hd">{head}</div>{body}</div>'


def fig_funnel(f):
    top = abs(num(f["rows"][0]["values"][0])) or 1
    return '<ol class="fg-fns">' + "".join(
        f'<li class="fg-fn{" em" if r.get("em") else ""}"><span class="fg-fn-t"><span class="num">{B.esc(r["values"][0])}</span> {B.title_html(r["label"])}</span>'
        f'<span class="fg-fn-b" style="width:{min(100, max(1.5, abs(num(r["values"][0])) / top * 100)):.1f}%"></span></li>' for r in f["rows"]) + "</ol>"


def fig_share(f):
    return '<ol class="fg-shs">' + "".join(
        f'<li class="fg-sh{" em" if r.get("em") else ""}"><span class="fg-sh-l">{B.title_html(r["label"])}</span><span class="fg-sh-v num">{B.esc(r["values"][0])}</span>'
        f'<span class="fg-sh-b"><i style="width:{max(0.6, pct(num(r["values"][0]), 0, 100)):.1f}%"></i></span></li>' for r in f["rows"]) + "</ol>" + axis("0", "100%")


def axis(a, b):
    return f'<p class="fg-axis" aria-hidden="true"><span>{a}</span><span>{b}</span></p>'


AX_ROW = '<li class="fg-ax" aria-hidden="true"><span></span><p class="fg-axis"><span>0</span><span>100%</span></p><span></span></li>'  # 막대 열 아래 0~100% 축(묶음 안 마지막 줄)


def fig_scale(f):
    """점 그림: 같은 단위 값 2~6개. 모두 %면 0~100% 축과 양끝 글자, 아니면 최솟값~최댓값에 여유를 둔 축(양끝 글자 없음)."""
    vals = [num(r["values"][0]) for r in f["rows"]]
    if is_pct([r["values"][0] for r in f["rows"]]):
        lo, hi, ends = 0, 100, AX_ROW
    else:
        pad = (max(vals) - min(vals)) * 0.12 or abs(max(vals)) * 0.12 or 1
        lo, hi, ends = min(vals) - pad, max(vals) + pad, ""
    rows = sorted(zip(f["rows"], vals, strict=True), key=lambda p: p[1])
    return '<ol class="fg-scs">' + "".join(
        f'<li class="fg-sc{" em" if r.get("em") else ""}"><span class="fg-sc-l">{B.title_html(r["label"])}</span><span class="fg-sc-t"><i style="left:{pct(v, lo, hi):.1f}%"></i></span>'
        f'<span class="fg-sc-v num">{B.esc(r["values"][0])}</span></li>' for r, v in rows) + ends + "</ol>"


def fig_rank(f):
    rows = sorted(f["rows"], key=lambda r: -num(r["values"][0]))
    return rank_rows([(B.title_html(r["label"]), r["values"][0], num(r["values"][0]), r.get("em"), False) for r in rows])


def fig_change(f):
    return '<ul class="fg-chs">' + "".join(
        f'<li class="fg-ch{" em" if r.get("em") else ""}"><span class="fg-ch-l">{B.title_html(r["label"])}</span><span class="fg-ch-v"><span class="num fg-ch-a">{B.esc(r["values"][0])}</span>'
        f'<span class="fg-ch-ar" aria-label="에서">→</span><span class="num fg-ch-z">{B.esc(r["values"][1])}</span></span></li>' for r in f["rows"]) + "</ul>"


def fig_facts(f):
    return '<dl class="fg-fx">' + "".join(f'<div{" class=\"em\"" if r.get("em") else ""}><dt>{B.title_html(r["label"])}</dt><dd>{B.title_html(r["values"][0])}</dd></div>'
                                          for r in f["rows"]) + "</dl>"


FIG = dict(compare=fig_compare, funnel=fig_funnel, share=fig_share, scale=fig_scale, rank=fig_rank, change=fig_change, facts=fig_facts)


def figure_html(t, f, ctr):
    """절 그림 하나(date는 사건 흐름 안의 빈 점이라 여기서 그리지 않음). 모양이 어긋난 그림은 건너뛴다(쪽 전체를 깨지 않게)."""
    if f.get("kind") not in FIG or not f.get("rows"):
        return ""
    try:
        inner = FIG[f["kind"]](f)
    except (KeyError, IndexError, TypeError, ValueError):
        return ""
    return f'<figure class="dg fg-{f["kind"]}">{cap(f.get("title") or "", f.get("note") or "")}{inner}{src_line(t, f.get("refs"), ctr)}</figure>'


def section_inner(t, s, idx, ctr):
    """절 본문: 단락마다 그 뒤에 (첫 단락이면 기존 도식) + figures(after = 그 단락 번호, 범위 밖은 마지막 단락 뒤)."""
    paras, figs = s["paragraphs"], [f for f in s.get("figures") or [] if f.get("kind") != "date"]
    last = max(len(paras) - 1, 0)
    at = lambda f: min(max(int(f.get("after") or 0), 0), last)  # noqa: E731
    if not paras:
        return visual_html(t, s, ctr) + "".join(figure_html(t, f, ctr) for f in figs)
    out = ""
    for j, p in enumerate(paras):
        out += B.para_html(t, p, ctr, f"sections[{idx}].paragraphs[{j}]")
        out += visual_html(t, s, ctr) if j == 0 else ""
        out += "".join(figure_html(t, f, ctr) for f in figs if at(f) == j)
    return out
