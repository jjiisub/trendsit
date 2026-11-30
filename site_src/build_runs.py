# 관리 화면: 소스·키워드, 실행 기록 3쪽(S7a): /runs/ 주차별 표 → /runs/<주>/ 날 → run 표 → /runs/<주>/<run>/ 수치 한 줄 + 단계 목록(JS 0).
# build.py가 render_all(b)로 부른다. b = build 모듈(page·esc·write·C 등 공용 도구를 인자로 받아 순환 import를 피함).
# 화면에 나가는 이름은 아래 표시 이름 사전 한곳에서 고른다(B1, S7a D-10·D-11 변경). 긴 표는 <details>로 접는다(B2, S7a D-14 변경).
import re
from datetime import date, datetime, timedelta

WEEKDAY = "월화수목금토일"
ARR = ' <span class="sep">→</span> '

# ---------------------------------------------------------------- 표시 이름(B1): 내부 이름 → 화면 이름. 사전에 없으면 원래 이름
KIND = {"weekly": "주간 브리핑", "nightly": "매일 분석", "steps": "수동 단계", "publish": "발행"}
STAGE = {"cluster": "묶기", "select": "선별", "write": "작성", "review": "검수"}
STEP = {"evidence": "근거 모으기", "normalize": "표기 통일", "cluster + decide": "묶기 + 같은 사건 판정", "editor_select": "편집장 선별",
        "writer ⇄ critic": "작성 ⇄ 검수", "weekly 끝": "주간 브리핑 끝", "collect": "수집", "filter": "관련성 거르기", "summarize": "요약 카드",
        "plan": "분석 계획", "deep_text": "글 깊이 읽기", "video": "영상 분석", "repo_analyze": "레포 분석", "export + build": "사이트 다시 만들기"}
ROLE = {"decide": "같은 사건 판정", "editor_select": "편집장 선별", "writer": "작성", "critic": "검수", "writer_revise": "고쳐 쓰기", "code": "코드 검사",
        "item_card": "요약 카드", "editor_plan": "분석 계획", "text_analyst": "글 분석", "video_analyst": "영상 분석", "repo_analyst": "레포 분석"}
WHO = {"code": "코드", "llm": "LLM", "agent": "에이전트"}
KEYS = {"clusters": "묶음", "multi_channel": "두 채널 이상", "decide_calls": "같은 사건 판정", "capped": "상한으로 판정 안 함", "blocked_size": "크기 상한으로 막힘",
        "auto_approved": "자동 승인", "rejected": "거절", "source": "선별 방식", "reconciled": "코드가 고친 판정", "past": "지난 토픽과의 관계",
        "excluded": "제외", "counts": "개수", "evidence": "근거 모으기", "cluster": "묶기", "select": "선별", "write_review": "작성 ⇄ 검수", "total": "합계",
        "filter_status": "거르기 결과", "filter_reason": "거른 이유", "attention": "확인 필요", "cost_usd": "비용", "tokens_in": "입력 토큰",
        "tokens_out": "출력 토큰", "log": "기록"}
STEP_KEYS = {"cluster + decide": {"candidates": "토픽이 될 수 있는 묶음"}, "normalize": {"candidates": "별칭 후보"}}
SECONDS = ("evidence", "cluster", "select", "write_review", "total")  # 주간 브리핑 끝의 단계별 걸린 초
CELL = {"select": "선정", "drop": "제외", "thin": "근거 부족", "low_relevance": "관련성 낮음", "duplicate": "중복", "other": "기타",
        "checked": "확인 필요 표시", "passed": "통과", "failed": "실패", "stopped": "중단"}
HEADS = {"a": "글 A", "b": "글 B"}
ORIGIN = {"code": "코드 검사", "critic": "검수자", "critic_fail": "검수 실패", "visual_dropped": "지운 시각 요소", "limit": "상한으로 뺌",
          "scrub": "근거 id 정리", "term": "표기 확인", "legacy": "사유 기록 없음(옛 형식)"}
STATUS_EXTRA = {"published": "발행됨", "stale": "끝 기록 없음"}
ALERT = ("partial", "failed", "stopped", "stale")
WORDS = ((r"\d{4}-W\d{2} weekly 끝", "주간 브리핑 끝"), (r"\battention (\d+)", r"확인 필요 \1"), (r"exit≠0 (\d+)", r"실패 단계 \1"),
         (r"\bexit 0\b", "종료 코드 0"), (r"\bexit (\d+)", r"종료 코드 \1 (실패)"), (r"\bitem_card\b", "요약 카드"), (r"\btext_queue\b", "글"),
         (r"\bvideo_queue\b", "영상"), (r"\brepo_queue\b", "레포"), (r"\bnew (\d+)", r"새 글 \1"), (r"\bsources (\d+)", r"소스 \1"),
         (r"\bfailed (\d+)", r"실패 \1"), (r"\bkeep (\d+)", r"통과 \1"), (r"\bdrop (\d+)", r"제외 \1"), (r"\btopics (\d+)", r"토픽 \1"),
         (r"\brounds\b", "검수 횟수"), (r"\bcode_rejects\b", "코드 반려"), (r"\bcritic_rejects\b", "검수자 반려"), (r"\bcheck_topics\b", "확인 필요"),
         (r"\bitems (\d+)", r"항목 \1"), (r"\btool (\d+)", r"도구 호출 \1"), (r"\bvideo (\d+)", r"영상 \1"), (r"\bdigests? (\d+)", r"요약 \1"),
         (r"\brepos (\d+)", r"레포 \1"), (r"\bfallback\b", "대체 계획"), (r"\bdecide (\d+)", r"같은 사건 판정 \1"), (r"\bdecide\b", "같은 사건 판정"),
         (r"\bthin\b", "근거 부족"), (r"\blow_relevance\b", "관련성 낮음"), (r"\blow_similarity\b", "유사도 낮음"), (r"\bkeyword_pass\b", "키워드 통과"),
         (r"\bno_keyword\b", "키워드 없음"), (r"\bexcluded:", "제외어 "), (r"\bduplicate\b", "중복"), (r"\brescued\b", "되살림"),
         (r"\bno_card\b", "카드 없음"), (r"\bno_digest\b", "요약 없음"), (r"\birrelevant_repo\b", "관련 없는 레포"), (r"\bdigest\b", "요약"),
         (r"\btext (\d+)", r"글 \1"), (r"\bgithub (\d+)", r"레포 \1"), (r"\bhigh (\d+)", r"높음 \1"), (r"\bmid (\d+)", r"중간 \1"), (r"\blow (\d+)", r"낮음 \1"),
         (r"\bchecked\b", "확인 필요 표시"), (r"\bpassed\b", "통과"), (r"\bstopped\b", "중단"))
CONFIG_RE = re.compile(r"\s*(?:/\s*)?\(?[\w.-]+\.ya?ml[^)/]*\)?\s*")  # 설정 파일명 꼬리("/ keywords.yaml 별칭", "(brief.yaml …)")


def words(b, text):
    """export가 만든 한 줄 글(line·목록 항목)의 내부 낱말을 화면 이름으로. 이스케이프 뒤에 바꾼다."""
    out = b.esc(text)
    for pat, rep in WORDS:
        out = re.sub(pat, rep, out)
    return b.nb_tokens(out)


def cell_text(b, c):
    m = re.fullmatch(r"(\w+)(?:\((\w+)\))?", str(c))
    if m and m[1] in CELL:
        return f'<span class="nb">{b.esc(CELL[m[1]] + (f"({CELL.get(m[2], m[2])})" if m[2] else ""))}</span>'
    return b.title_html(c)  # 제목·이유 같은 글은 낱말을 바꾸지 않고 묶기만(낱말 바꾸기는 export가 만든 줄 글에만)


def run_path(r):
    return f'/runs/{r["week"]}/{r["id"]}/'


def dur_text(sec):
    return "-" if sec is None else f"{round(sec)}초" if sec < 60 else f"{round(sec / 60)}분"


def cost_text(c):
    return "$0" if not c else f"${c:.3f}"


def hm(ts):
    return ts[11:16]


def day_text(day):
    d = date.fromisoformat(day)
    return f"{d.month}.{d.day} {WEEKDAY[d.weekday()]}"


def mode_text(m):
    return "자동" if m == "auto" else "수동"


def k_text(n):
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def status_of(b, r):
    """'running'인데 끝 기록 없이 24시간 넘게 지난 run은 'stale'(끝 기록 없음, U3-F-04)."""
    if r["status"] == "running" and not r.get("end"):
        newest = max(datetime.fromisoformat(x["at"]) for x in b.C.d["runs"])
        if newest - datetime.fromisoformat(r["at"]) > timedelta(hours=24):
            return "stale"
    return r["status"]


def status_html(b, s):
    """상태 글자. 문제가 있는 상태만 테두리(.check). '확인 필요' 배지와는 다른 글자(U3-F-04)."""
    label = b.STATUS_LABELS.get(s) or STATUS_EXTRA.get(s, s)
    return f'<span class="state{" check" if s in ALERT else " ok"}">{b.esc(label)}</span>'


def stage_text(label):
    """weekly 라벨(from cluster, from select until select, from review topic x, cluster 2026-W41) → '묶기부터' 등."""
    m = re.match(r"(?:from )?(\w+)(?: until (\w+))?", label or "")
    if not m or m[1] not in STAGE:
        return label
    return STAGE[m[1]] + ("만" if m[2] == m[1] else f"부터 {STAGE.get(m[2], m[2])}까지" if m[2] else "부터")


def topic_title(b, tid):
    t = b.C.topics.get(tid)
    return b.title_html(t["title"]) if t else b.esc(tid)


# ---------------------------------------------------------------- 관리 화면 공용(조작 요소 없음)
def ops_page(b, title, active, path, meta, inner):
    return b.page(f"{title} - TrendsIT", f'<main class="wrap ops"><div class="ph"><h1>{b.esc(title)}</h1><p class="meta">{meta}</p></div>{inner}</main>', active, path)


def table(b, heads, rows, nums=(), cls="stack2"):
    """heads: 열 이름, rows: 셀 HTML 목록의 목록(첫 칸은 행 머리). nums: 오른쪽 정렬할 열 번호.
    모바일(639px 이하)은 행마다 두 줄: 머리 + 나머지 칸을 이름표(data-k)와 함께(U3-F-06)."""
    th = "".join(f'<th scope="col"{" class=\"num\"" if i in nums else ""}>{h}</th>' for i, h in enumerate(heads))
    tr = "".join(f'<tr><th scope="row">{r[0]}</th>' + "".join(f'<td data-k="{heads[i]}"{" class=\"num\"" if i in nums else ""}>{c}</td>'
                                                          for i, c in enumerate(r[1:], 1)) + "</tr>" for r in rows)
    return f'<div class="dtable-wrap"><table class="dtable {cls}"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


def state(b, label, alert=False):
    return f'<span class="state {"check" if alert else "quiet"}">{b.esc(label)}</span>'


def render_sources(b):
    wid = b.C.latest["id"]
    rows, bad = [], 0
    for s in sorted(b.C.d["sources"], key=lambda s: (b.CH_ORDER.index(s["channel"]), s["name"])):
        last, wk = s.get("last"), s["weeks"].get(wid, {})
        if not s["enabled"]:
            st = state(b, "꺼짐")
        elif last and last["status"] != "ok":
            st, bad = state(b, b.STATUS_LABELS.get(last["status"], last["status"]), True), bad + 1
        else:
            st = state(b, "정상") + ('<span class="dim"> / 이 주 0건</span>' if not wk.get("collected") else "")  # U3-F-10
        name = f'<a href="{b.esc(s["url"])}">{b.esc(s["name"])}</a>' if b.link(s.get("url")) else b.esc(s["name"])
        lastc = "-" if not last else f'<span class="nb">{b.mdhm(last["at"])}</span>, 새 글 {last["count"]}건'
        if s.get("last_error"):
            lastc += f'<br><span class="dim">{b.esc(s["last_error"])}</span>'
        rows.append([name, b.C.d["meta"]["channel_labels"][s["channel"]], st, wk.get("collected", 0), wk.get("used_in_topics", 0), lastc])
    todo = (f'<p class="todo"><b>확인할 것</b> 마지막 수집이 정상이 아닌 소스 {bad}개</p>' if bad
            else '<p class="meta allok">모든 소스의 마지막 수집 정상</p>')
    n_on = sum(s["enabled"] for s in b.C.d["sources"])
    lw = b.C.latest
    return ops_page(b, "소스", "sources", "/sources/", f'켜진 소스 {n_on} {b.SEP} 전체 {len(b.C.d["sources"])} {b.SEP} 수집 수는 {b.esc(lw["label"])}(<span class="nb">{b.esc(lw["range"])}</span>) 기준',
                    todo + table(b, ["이름", "채널", "상태", "이번 주 수집", "토픽에 쓰인 수", "마지막 수집"], rows, nums=(3, 4)))


KEYWORD_TOPIC_LINKS_MAX = 5


def render_keywords(b):
    """최근 주부터(U3-F-14): 관련 토픽은 최근 토픽부터, 언급 수는 주 이름과 함께."""
    kw = b.C.d["keywords"]
    rows = []
    for k in kw["items"]:
        ids = sorted((i for i in k["topics"] if i in b.C.topics), key=lambda i: (b.C.topics[i]["week"], -b.C.topics[i].get("rank", 0)), reverse=True)
        shown = ", ".join(f'<a href="{b.topic_path(b.C.topics[i])}">{b.title_html(b.C.topics[i]["title"])}</a>' for i in ids[:KEYWORD_TOPIC_LINKS_MAX])
        extra = len(ids) - KEYWORD_TOPIC_LINKS_MAX
        links = (shown + (f', 외 {extra}개' if extra > 0 else "")) if ids else "-"
        ments = b.SEP.join(f'<span class="nb">{b.esc(b.C.weeks[w]["label"] if w in b.C.weeks else w)} {m}</span>' for w, m in reversed(list(zip(kw["weeks"], k["mentions"], strict=False))))
        rows.append([b.esc(k["name"]), b.esc(", ".join(k["aliases"])) or "-", ments, links])
    return ops_page(b, "키워드", "keywords", "/keywords/", f'관심 키워드 {len(rows)}개 {b.SEP} 언급 수와 관련 토픽은 최근 주부터',
                    table(b, ["이름", "별칭", "최근 4주 언급 수", "관련 토픽"], rows))


# ---------------------------------------------------------------- /runs/ 주차별 표
def render_weeks(b):
    rows = []
    for rw in b.C.d["run_weeks"]:
        w = rw["weekly"]
        extra = ", ".join(x for x in (f'일부 단계 {w["partial"]}' if w["partial"] else "", f'토픽 다시 쓰기 {w["topic"]}' if w["topic"] else "") if x)
        weekly = str(w["total"]) + (f' <span class="dim">({extra})</span>' if extra else "")
        rows.append([f'<a href="/runs/{rw["week"]}/">{b.esc(rw["label"])}</a>', f'<span class="nb">{b.esc(rw["range"])}</span>', f'{rw["nightly_days"]}/7', weekly,
                     f'<span class="nb">{b.mdhm(rw["published_at"])}</span>' if rw["published_at"] else "-"])
    return ops_page(b, "실행 기록", "runs", "/runs/", "매일 02:00 매일 분석, 월요일 07:00 주간 브리핑. 주차마다 날짜별 실행",
                    table(b, ["주차", "기간", "매일 분석", "주간 브리핑", "발행"], rows, nums=(2,)))


# ---------------------------------------------------------------- /runs/<주>/
def result_text(b, r):
    """결과 열을 이름 붙은 글로(U3-F-03, 범례 없음)."""
    res, s = r["result"], r["summary"] or {}
    if r["kind"] == "nightly":
        if "collected" not in s:
            return f'단계 {len(r["steps"]) or res["steps"]}' + (f' / 실패 단계 {res["failed"]}' if res["failed"] else "")
        return ARR.join(f"{k} {s[v]}" for k, v in (("수집", "collected"), ("통과", "filter_keep"), ("요약", "cards"))) + (f' / 실패 단계 {res["failed"]}' if res["failed"] else "")
    if r["kind"] == "steps":
        parts = []
        for k, sts in res["kinds"].items():
            n = sum(sts.values())
            parts.append(f"{STEP.get(k, k)} ×{n}" + ("" if list(sts) == ["ok"] else " (" + ", ".join(f"{b.STATUS_LABELS.get(x, x)} {c}" for x, c in sts.items()) + ")"))
        return " / ".join(parts)
    if r["topic_id"]:
        return f'토픽 {res["topics"]} / 단계 {res["steps"]}'
    num = lambda k: "-" if res[k] is None else str(res[k])  # noqa: E731
    chain = ARR.join(f"{lb} {num(k)}" for lb, k in (("묶음", "clusters"), ("후보", "candidates"), ("토픽", "topics")))  # 선정 수는 run 쪽 수치 글에
    return f'{chain} / <span class="nb">코드 반려 {num("code_rejects")}</span> / <span class="nb">확인 필요 {num("check_topics")}</span>'


def run_cell(b, r):
    cur = ' <span class="cur">발행본</span>' if r["current"] else ""
    if r["kind"] == "steps":
        return f'<span class="r-run">{KIND["steps"]}</span>'
    if r["kind"] == "nightly":
        name, note = KIND["nightly"], b.esc(r["label"].removeprefix("nightly ")) + "분"
    elif r["topic_id"]:
        name, note = "토픽 다시 쓰기", b.esc(r["topic_id"])  # 목록은 짧은 토픽 id(보조 글자), 제목은 run 쪽 머리에
    else:
        name, note = KIND["weekly"], b.esc(stage_text(r["label"]))
    label = f'<a class="r-run" href="{run_path(r)}">{name} <span class="r-note">{note}</span></a>{cur}'
    return f'<span class="r-sub"><span class="r-mark">└</span>{label}</span>' if r["sub"] else label


def run_row(b, r):
    cls = ' class="tr-sub"' if r["sub"] else ' class="tr-steps"' if r["kind"] == "steps" else ""
    tail = b.SEP.join([dur_text(r["duration_sec"]), cost_text(r["cost_usd"])])
    return (f'<tr{cls}><td class="nw">{hm(r["at"])}</td><td class="nw dim">{mode_text(r["mode"])}</td><td class="r-runc">{run_cell(b, r)}</td>'
            f'<td class="r-res">{result_text(b, r)}</td><td class="num dim r-x">{tail}</td><td class="r-tail">{status_html(b, status_of(b, r))}</td></tr>')


def publish_row(b, rw):
    w = b.C.weeks.get(rw["week"])
    name = f'<a class="r-run" href="{b.week_path(w)}">발행 <span class="r-note">{b.esc(rw["label"])} 브리핑</span></a>' if w else '<span class="r-run">발행</span>'
    res = f'토픽 {w["topic_count"]}개 공개' if w else "-"
    return (f'<tr><td class="nw">{hm(rw["published_at"])}</td><td class="nw dim">-</td><td class="r-runc">{name}</td><td class="r-res">{res}</td>'
            f'<td class="num dim r-x"></td><td class="r-tail">{status_html(b, "published")}</td></tr>')


def render_week(b, rw, idx):
    runs = [r for r in b.C.d["runs"] if r["week"] == rw["week"]]
    days = {}
    for r in runs:
        days.setdefault(r["day"], []).append((r["at"], run_row(b, r), 1))
    if rw["published_at"]:
        days.setdefault(rw["published_at"][:10], []).append((rw["published_at"], publish_row(b, rw), 0))
    body = ""
    for day in sorted(days, reverse=True):
        rows = sorted(days[day], key=lambda x: x[0], reverse=True)
        n_run, n_pub = sum(x[2] for x in rows), sum(1 - x[2] for x in rows)  # 줄 수 = 실행 + 발행(U3-F-05 5)
        cnt = f"실행 {n_run}" + (f" / 발행 {n_pub}" if n_pub else "")
        body += f'<tr class="rt-day"><th scope="rowgroup" colspan="6">{day_text(day)} <span class="dim">{cnt}</span></th></tr>' + "".join(x[1] for x in rows)
    head = ("<colgroup><col class=\"c-t\"><col class=\"c-m\"><col class=\"c-run\"><col><col class=\"c-x\"><col class=\"c-s\"></colgroup>"
            '<thead><tr><th scope="col">시각</th><th scope="col">자동/수동</th><th scope="col">실행</th><th scope="col">결과</th>'
            '<th scope="col" class="num">걸린 시간 / 비용</th><th scope="col" class="r-tail">상태</th></tr></thead>')
    rws = b.C.d["run_weeks"]
    nav = []
    if idx + 1 < len(rws):
        nav.append(f'<a href="/runs/{rws[idx + 1]["week"]}/">← {b.esc(rws[idx + 1]["label"])}</a>')
    if idx:
        nav.append(f'<a href="/runs/{rws[idx - 1]["week"]}/">{b.esc(rws[idx - 1]["label"])} →</a>')
    total = sum(r["cost_usd"] or 0 for r in runs)
    meta = b.SEP.join([f'<span class="nb">{b.esc(rw["range"])}</span>', f'매일 분석 {rw["nightly_days"]}/7', f"이 주 비용 합계 {cost_text(total)}"])
    inner = (f'<div class="ph"><p class="meta crumb"><a href="/runs/">실행 기록</a>{b.SEP}{b.esc(rw["label"])}</p><h1>{b.esc(rw["label"])}</h1><p class="meta">{meta}</p></div>'
             f'<div class="rt-wrap"><table class="rt v1">{head}<tbody>{body}</tbody></table></div>'
             + (f'<nav class="wk-nav" aria-label="주 이동">{"".join(nav)}</nav>' if nav else ""))
    return b.page(f'실행 기록 {rw["label"]} - TrendsIT', f'<main class="wrap ops">{inner}</main>', "runs", f'/runs/{rw["week"]}/')


# ---------------------------------------------------------------- /runs/<주>/<run>/
def flow_html(b, r):
    """수치 레일 대신 한 줄 글(U3-F-11): 묶음 → 후보 → 선정 → 토픽 → 발행 / 검수 요약. 값이 없는 칸은 뺀다."""
    s = r["summary"]
    if not s:
        return ""
    seq = lambda items: ARR.join(f'{k} <b>{s[v]}</b>' for k, v in items if s.get(v) is not None)  # noqa: E731
    if r["kind"] == "weekly":
        lines = [seq((("묶음", "clusters"), ("후보", "candidates"), ("선정", "selected"), ("토픽", "topics"), ("발행", "published")))]
        rounds = ", ".join(f"{k}번 만에 통과 {v}" for k, v in (s.get("rounds") or {}).items() if v)
        rev = [f"검수 {rounds}" if rounds else "", *(f"{lb} {s[k]}" for lb, k in (("코드 반려", "code_rejects"), ("검수자 반려", "critic_rejects"),
                                                                             ("확인 필요 표시로 발행", "check_topics")) if s.get(k) is not None)]
        lines.append(b.SEP.join(x for x in rev if x))
    else:
        lines = [seq((("수집", "collected"), ("통과", "filter_keep"), ("요약 카드", "cards"))),
                 f'분석 계획: 글 {s["deep_text"]}, 영상 {s["video"]}, 레포 {s["repo"]}{b.SEP}실패 단계 {s["exit_nonzero"]}']
    return "".join(f'<p class="flow">{x}</p>' for x in lines if x)


def who_html(b, who):
    if who["kind"] == "code":
        return f'<span class="who">{WHO["code"]}</span>'
    sub = " ".join(x for x in (b.esc(who["model"] or ""), f'×{who["n"]}' if who["n"] else "") if x)
    return (f'<span class="who">{WHO.get(who["kind"], who["kind"])} {b.esc(ROLE.get(who["role"], who["role"] or ""))}'
            + (f' <span class="dim">{sub}</span>' if sub else "") + "</span>")


def table_html(b, head, rows, cls=""):
    """상세 표. 모바일은 행을 블록으로 쌓고 칸마다 이름표(data-k, U3-F-01)."""
    heads = [HEADS.get(h, h) for h in head]
    num = lambda i: ' class="num"' if head[i] in ("확신도", "깊이", "순위") else ""  # noqa: E731
    th = "".join(f'<th scope="col"{num(i)}>{b.esc(h)}</th>' for i, h in enumerate(heads))
    tr = "".join(f'<tr><th scope="row">{cell_text(b, r[0])}</th>' + "".join(f'<td data-k="{b.esc(heads[i])}"{num(i)}>{cell_text(b, c)}</td>' for i, c in enumerate(r[1:], 1))
                 + "</tr>" for r in rows)
    return f'<div class="dtable-wrap"><table class="dtable stack {cls}"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


def fold(summary, inner):
    """긴 표·목록 접기(B2). 머리에 개수."""
    return f'<details class="fold"><summary>{summary}</summary>{inner}</details>' if inner else ""


def split_table(b, blk):
    """판정 표는 같은 사건 먼저(U3-F-13), 다른 사건 쌍은 접음. 선별 표는 선정만 펴고 제외는 접음(B2)."""
    head, rows = blk["head"], blk["rows"]
    if head[0] == "a":
        keep, rest, what = [r for r in rows if r[2] != "다름"], [r for r in rows if r[2] == "다름"], "다른 사건으로 판정한 쌍"
    elif head[0] == "순위":
        keep, rest, what = [r for r in rows if r[2] == "select"], [r for r in rows if r[2] != "select"], "제외한 후보"
    else:
        return table_html(b, head, rows)
    shown = table_html(b, head, keep) if keep else ""
    return shown + fold(f"{what} {len(rest)}개", table_html(b, head, rest) if rest else "")


def kv_html(b, name, items):
    keys = {**KEYS, **STEP_KEYS.get(name, {})}
    val = lambda k, v: dur_text(float(v)) if name == "weekly 끝" and k in SECONDS and re.fullmatch(r"[\d.]+", str(v)) else words(b, v)  # noqa: E731
    return '<dl class="kv">' + "".join(f"<dt>{b.esc(keys.get(k, k))}</dt><dd>{val(k, v)}</dd>" for k, v in items) + "</dl>"


def list_html(b, items):
    """설정 그대로인 항목(설정 파일명 꼬리가 붙은 별칭)은 개수만 보이고 목록은 접는다(U3-F-13, B2). 파일명은 내지 않는다."""
    same = [CONFIG_RE.sub("", x) for x in items if CONFIG_RE.search(x)]
    own = [x for x in items if not CONFIG_RE.search(x)]
    out = '<ul class="pl">' + "".join(f"<li>{words(b, x)}</li>" for x in own) + "</ul>" if own else ""
    return out + fold(f"설정 그대로인 별칭 {len(same)}개", '<ul class="pl">' + "".join(f"<li>{b.esc(x)}</li>" for x in same) + "</ul>" if same else "")


def topic_html(b, i, t):
    chk = t["status"] == "checked"
    status = f'<span class="check">{CELL["checked"]}</span>' if chk else b.esc(CELL.get(t["status"], t["status"] or "-"))
    meta = b.SEP.join([f'검수 {t["final_round"] if t["final_round"] is not None else "-"}번', status,
                       f'<span class="nb">입력 {k_text(t["tokens_in"])} / 출력 {k_text(t["tokens_out"])} 토큰</span>', cost_text(t["cost_usd"])])
    chain = ARR.join(f'<span class="nb{" hit" if n == "code" and x.startswith(("반려", "checked", "failed", "stopped")) else ""}">{b.esc(ROLE.get(n, n))}</span> {words(b, x)}'
                     for n, x in t["chain"])
    issues = fold(f'반려 지적 {len(t["issues"])}개', table_html(b, ["위치", "종류", "지적", "수정"], t["issues"])) if t["issues"] else ""
    issues += check_reasons(b, t["topic_id"])
    return (f'<div class="tp"><div class="tp-s"><span class="tp-n">{t["rank"]}</span><span><span class="tp-h">{b.title_html(t["title"])}</span>'
            f'<br><span class="tp-m">{meta}</span></span></div>'
            f'<div class="tp-b"><p class="tp-chain">{chain}</p>{issues}</div></div>')


def check_reasons(b, tid):
    """배지 사유(관리 화면만, 2026-11-30 (b)): 이 run이 공개판일 때 위치마다 유래·종류·사유·최종판에 남았는지·공개 표시 여부."""
    adm = (b.C.topics.get(tid) or {}).get("check_admin") or {}
    recs = adm.get("records") or [] if adm.get("run_id") == getattr(b.C, "cur_run", None) else []
    rows = [[r.get("sub_loc") or r["loc"], ORIGIN.get(r["origin"], r["origin"]), r.get("type") or "-", r.get("comment") or "-",
             "남음" if r.get("still_present") else "해소", "공개 표시" if r.get("public") else "관리만"] for r in recs]
    n_pub = sum(1 for r in recs if r.get("public"))
    return fold(f"배지 사유 {len(rows)}개(공개 표시 {n_pub})", table_html(b, ["위치", "유래", "종류", "사유", "최종판", "공개"], rows)) if rows else ""


def detail_html(b, name, blocks):
    out = []
    for blk in blocks:
        if blk["type"] == "kv":
            out.append(kv_html(b, name, blk["items"]))
        elif blk["type"] == "list":
            names = getattr(b.C, "src_names", {})
            out.append(list_html(b, [re.sub(r"^[\w-]+(?=:)", lambda m: names.get(m[0], m[0]), x) for x in blk["items"]]))
        elif blk["type"] == "table":
            out.append(split_table(b, blk))
        else:
            out.append('<div class="tps">' + "".join(topic_html(b, i, t) for i, t in enumerate(blk["items"], 1)) + "</div>")
    return "".join(out)


def failed_steps(r):
    """실패 단계 = 종료 코드가 0이 아닌 단계(line의 exit n). 확인 필요(attention)와 구분(U3-F-04)."""
    return [STEP.get(s["name"], s["name"]) for s in r["steps"] if re.search(r"\bexit [1-9]", s["line"])]


def step_html(b, s):
    att = ' <span class="check">확인 필요</span>' if s["attention"] else ""
    tail = b.SEP.join(x for x in (dur_text(s["duration_sec"]) if s["duration_sec"] is not None else "", cost_text(s["cost_usd"]) if s["cost_usd"] else "") if x)
    d = f'<div class="st-d">{detail_html(b, s["name"], s["detail"])}</div>' if s["detail"] else ""
    return (f'<li class="st"><div class="st-t">{s["t"]}</div><div><div class="st-h"><span class="st-n">{b.esc(STEP.get(s["name"], s["name"]))}</span>'
            f'{" ".join(who_html(b, w) for w in s["who"])}{att}<span class="st-x">{tail}</span></div>'
            f'<div class="st-l">{words(b, s["line"])}</div>{d}</div></li>')


def run_title(b, r, rw):
    """h1(U3-F-12): 매일 분석 11.29분 / 주간 브리핑 11월 4주차 / 토픽 다시 쓰기: 제목. 주차 표기는 '11월 4주차' 하나로."""
    if r["kind"] == "nightly":
        return f'{KIND["nightly"]} {b.esc(r["label"].removeprefix("nightly "))}분'
    if r["topic_id"]:
        return f'토픽 다시 쓰기: {topic_title(b, r["topic_id"])}'
    return f'{KIND["weekly"]} {b.esc(rw["label"])}'


def render_run(b, r):
    b.C.cur_run = r["id"]
    rw = b.C.rws[r["week"]]
    title = run_title(b, r, rw)
    crumb = b.SEP.join(['<a href="/runs/">실행 기록</a>', f'<a href="/runs/{r["week"]}/">{b.esc(rw["label"])}</a>', KIND.get(r["kind"], r["kind"])])
    st = status_of(b, r)
    sub = [*([b.esc(stage_text(r["label"]))] if r["kind"] == "weekly" and not r["topic_id"] else []), f'실행 <span class="nb">{day_text(r["day"])} {hm(r["at"])}</span>',
           mode_text(r["mode"]), dur_text(r["duration_sec"]), cost_text(r["cost_usd"]), status_html(b, st)]
    fails = failed_steps(r)
    note = ""
    if fails:
        note = f'<p class="fail">실패 단계: {b.esc(", ".join(fails))}</p>'
    elif not r["steps"]:
        note = '<p class="fail">단계 기록 없음. 시작 직후 멈췄거나 기록이 남지 않은 실행</p>' if st != "ok" else '<p class="fail">단계 기록 없음</p>'
    n_att = sum(s["attention"] for s in r["steps"])
    steps = (f'<h2>단계 {len(r["steps"])} <span class="meta">확인 필요 {n_att}</span></h2><ol class="steps">{"".join(step_html(b, s) for s in r["steps"])}</ol>'
             if r["steps"] else "")
    inner = (f'<div class="ph rh"><p class="meta crumb">{crumb}</p><h1>{title}</h1><p class="meta">{b.SEP.join(sub)}</p>{note}'
             f'{f"<div class=\"flows\">{flow_html(b, r)}</div>" if r["summary"] else ""}</div>{steps}')
    plain = re.sub(r"<[^>]+>", "", title)
    return b.page(f"{plain} 실행 기록 - TrendsIT", f'<main class="wrap ops">{inner}</main>', "runs", run_path(r))


def render_all(b):
    runs = b.C.d["runs"]
    for r in runs:
        if r["kind"] == "steps" and r["steps"]:
            raise b.BuildError(f'runs[{r["id"]}]: kind steps인데 steps가 비어 있지 않음')
        if r["week"] not in b.C.rws:
            raise b.BuildError(f'runs[{r["id"]}]: week {r["week"]}가 run_weeks에 없음')
    b.C.src_names = {s["id"]: s["name"] for s in b.C.d["sources"] if s.get("id")}  # 수집 목록의 소스 id → 이름(U3-F-15)
    b.write("sources/index.html", render_sources(b))
    b.write("keywords/index.html", render_keywords(b))
    b.write("runs/index.html", render_weeks(b))
    for i, rw in enumerate(b.C.d["run_weeks"]):
        b.write(f'runs/{rw["week"]}/index.html', render_week(b, rw, i))
    for r in runs:
        if r["kind"] != "steps":
            b.write(f'runs/{r["week"]}/{r["id"]}/index.html', render_run(b, r))
