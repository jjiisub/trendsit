# TrendsIT 사이트 검증(S6a). 실행: uv run python site_src/check.py [--fixture | --site DIR --data FILE]
# 정적 검사(C-3~C-5, 링크, 글꼴·CSS, 관리 화면) → 관문 9(Chromium·WebKit) + 동작(툴팁, 탭, 옆 열, 종이 열기·닫기)은 gate.js(Node, 전역 playwright-core).
# 공개 화면 쪽 검사(스크립트 규칙, 관리 링크 0, S6-1 내용, 종이 판정)는 check_public.py(2026-12-01 나눔).
# 인자 없이 돌리면 site/(실데이터)를 data/site.json 기준으로, --fixture면 tests/fixtures/site/site.json을 임시 폴더에 빌드해서 같은 기준으로 검사.
# 하나라도 실패하면 종료 코드 1(실패 목록을 끝에 다시 출력). 브라우저 측정 도구를 못 찾으면 그것도 실패(건너뛰지 않음).
import argparse
import functools
import glob
import html
import http.server
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from html.parser import HTMLParser

import check_public as cp

SRC = pathlib.Path(__file__).resolve().parent
ROOT = SRC.parent
FIXTURE = ROOT / "tests" / "fixtures" / "site" / "site.json"
FORBIDDEN_TEXT = ("동작 안 함", "예시")
OPS_BANNED = ("button", "form", "input", "select", "textarea")
BANNED = re.compile(r"Traceback|/Users/|(?<![A-Za-z0-9_])data/|\.py:|Bearer|localhost|\bsk-[A-Za-z0-9_-]{8,}")  # 단어 속 `metadata/`·`task-` 같은 낱말은 아님
# B1(사용자 결정 11/30, S7a D-10·D-11 변경): 상태는 한국어 표시 이름으로, 내부 이름(DB 칸·설정 파일·영문 상태)은 화면에 내지 않는다
STATE_WORDS = {"정상", "일부 실패", "실패", "건너뜀", "중단", "실행 중", "발행됨", "끝 기록 없음", "꺼짐"}
INTERNAL_WORDS = ("weeks.published_at", ".yaml", "attention", "exit≠0", "current", "check_topics", "code_rejects")
MAX_SITE_JSON = 3 * 1024 * 1024  # C-6
VOID = {"meta", "link", "br", "wbr", "img", "input", "hr", "source", "col"}
results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags, self.links, self.ids, self.titles, self.text, self.classes, self.pn = {}, [], set(), 0, [], [], []
        self.open, self.mismatch = [], 0  # 태그 중첩 어긋남 수
        self.tiles, self._tiles_stack = [], []  # .tiles 블록마다 (n{k} 선언값, 실제 .tile 자식 수)
        self.class_stack = []  # self.open과 같은 깊이로 쌓는 조상 class 집합(006-C1-17: &t= 링크 범위를 영상 타임라인 조각으로 좁힘)
        self.timeline_links = []  # .vgo·.vtl·.simg 안에서 나온 href만(글 출처의 &t= 쿼리 오탐 방지)
        self.plain = []  # code 밖 글자(짝 없는 == 검사, U2-02)
        self.scripts, self.rows, self.buttons = [], [], []  # (src, 글), #topics 안 a.row의 href, button의 popovertarget(없으면 None)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = set(a.get("class", "").split())
        if tag not in VOID:
            self.open.append(tag)
            self.class_stack.append(cls | ({"#" + a["id"]} if a.get("id") else set()))
        if tag == "script":
            self.scripts.append([a.get("src"), ""])
        if tag == "button":
            self.buttons.append(a.get("popovertarget"))
        if tag == "a" and "row" in cls and any("#topics" in frame for frame in self.class_stack):
            self.rows.append(a.get("href"))
        self.tags[tag] = self.tags.get(tag, 0) + 1
        if "id" in a:
            self.ids.add(a["id"])
        if "title" in a and tag != "link":
            self.titles += 1
        if "class" in a:
            self.classes.append((tag, a["class"].split()))
            if tag == "dl" and "figs" in cls:
                n = next((c[1:] for c in cls if c.startswith("n") and c[1:].isdigit()), None)
                self._tiles_stack.append({"depth": len(self.open), "n": n, "count": 0})
            elif tag == "div" and "fig" in cls and self._tiles_stack and len(self.open) == self._tiles_stack[-1]["depth"] + 1:
                self._tiles_stack[-1]["count"] += 1
        if tag == "a" and {"pn-prev", "pn-next"} & cls:
            self.pn.append(a["href"])
        if tag == "a" and "href" in a and {"vs", "vtl", "simg"} & {c for frame in self.class_stack for c in frame}:
            self.timeline_links.append(a["href"])
        for k in ("href", "src"):
            if a.get(k) is not None:
                self.links.append((tag, a.get("rel", ""), k, a[k]))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if tag == "dl" and self._tiles_stack and len(self.open) == self._tiles_stack[-1]["depth"]:
            e = self._tiles_stack.pop()
            self.tiles.append((e["n"], e["count"]))
        if self.open and self.open[-1] == tag:
            self.open.pop()
            self.class_stack.pop()
        else:
            self.mismatch += 1
            if tag in self.open:
                while True:
                    popped, _ = self.open.pop(), self.class_stack.pop()
                    if popped == tag:
                        break

    def handle_data(self, data):
        if self.open and self.open[-1] == "script":
            self.scripts[-1][1] += data  # 스크립트 글은 화면 글자가 아니다
            return
        self.text.append(data)
        if "code" not in self.open:
            self.plain.append(data)


def parse(path):
    p = Page()
    p.feed(path.read_text(encoding="utf-8"))
    return p


def page_url(site, f):
    rel = f.relative_to(site).as_posix()
    return "/" + rel[: -len("index.html")] if rel.endswith("index.html") else "/" + rel


def is_internal(href):
    return not re.match(r"^([a-z][a-z0-9+.-]*:|//)", href, re.I)


def _check_markup_links(site, data, pages, files):
    """A7 페이지 존재, M-1 마크업, M-2 근거 id 노출, C-3 내부 링크, A5 링크 규칙. 계속 돌아도 되면 True."""
    missing = [p for p in ("index.html", "404.html", "week/index.html", "about/index.html") if not (site / p).exists()]
    check("A7 페이지 존재: 홈, 404, 전체 주차, 소개", not missing, f"html {len(files)}개, 없는 것 {missing[:2]}")
    moved = [f for f in files if f.relative_to(site).parts[0] in ("runs", "sources", "keywords")]
    not_stub = [page_url(site, f) for f in moved if f.name != "index.html" or len(f.relative_to(site).parts) != 2
                or 'http-equiv="refresh" content="0; url=/"' not in f.read_text(encoding="utf-8")]
    check("공개 사이트의 옛 관리 주소(/runs/·/sources/·/keywords/)는 /로 보내는 쪽 하나씩만(12/1 관리 영역으로 옮김)",
          len(moved) == 3 and not not_stub, f"{len(moved)}쪽, 아닌 것 {not_stub[:2]}")
    admin = site.parent / "site_admin"
    if admin.is_dir():
        runs_pages = ["runs/index.html", *(f'runs/{w["week"]}/index.html' for w in data["run_weeks"]),
                      *(f'runs/{r["week"]}/{r["id"]}/index.html' for r in data["runs"] if r["kind"] != "steps")]
        miss = [p for p in runs_pages if not (admin / p).exists()]
        n_admin = len(list((admin / "runs").rglob("*.html"))) if (admin / "runs").is_dir() else 0
        check("A7 관리 영역 실행 기록(site_admin/runs: 주차별·주마다 run 목록·run 1건마다, C-3), runs/weeks/ 없음",
              not miss and not (admin / "runs" / "weeks").exists() and n_admin == len(runs_pages), f"없는 것 {miss[:2]}, {n_admin}/{len(runs_pages)}")
    broken = [f"{page_url(site, f)} 중첩 어긋남 {p.mismatch}" for f, p in pages.items() if p.mismatch or p.open]
    # 빌드가 만든 깨짐만: 엔티티가 태그로 쪼개짐(&#<span ..>x27</span>;). 데이터 원문 글자(<span, &amp;)는 &lt;span, &amp;amp;로 나가므로 걸리지 않음
    broken += [f"{page_url(site, f)} 엔티티가 태그로 쪼개짐" for f in pages if re.search(r"&#?\w*<", f.read_text(encoding="utf-8"))]
    check("M-1 마크업 무결성: 태그 중첩 어긋남 0, 엔티티가 태그로 쪼개진 곳 0", not broken, "; ".join(broken[:3]))
    leak = [page_url(site, f) for f, p in pages.items() if re.search(r"\[(?:it|og|vd|rp|sl):[\w./#@:-]+|#q\d+|#f\d+", f.read_text(encoding="utf-8"))
            or ("/admin/runs/" not in page_url(site, f) and re.search(r"(?<![\w/])(?:it|og|vd|rp|sl):\d", "".join(p.plain)))]
    check("M-2 내부 근거 id([it:8#q2]·sl:·vd:·rp:#f·, 공개 쪽은 괄호 없는 it:3167도) 노출 0", not leak, "; ".join(leak[:3]))
    eq = [page_url(site, f) for f, p in pages.items() if "==" in "".join(p.plain)]
    check("M-3 짝 없는 형광 표시(==) 노출 0(코드 안 제외, U2-02)", not eq, "; ".join(eq[:3]))
    # C-3 내부 링크의 대상 파일·앵커
    bad = []
    for f, p in pages.items():
        for tag, _rel, _k, href in p.links:
            if not is_internal(href) or href in ("", "/admin/"):   # 관리 화면은 공개 site 밖(같은 출처의 Access 뒤)
                continue
            u = urllib.parse.urlparse(urllib.parse.urljoin("http://x" + page_url(site, f), href))
            path = urllib.parse.unquote(u.path)
            target = site / (path.lstrip("/") + ("index.html" if path.endswith("/") else ""))
            if not target.is_file():
                bad.append(f"{page_url(site, f)} → {href}")
            elif u.fragment and target.suffix == ".html":
                tp = pages.get(target) or parse(target)
                if u.fragment not in tp.ids:
                    bad.append(f"{page_url(site, f)} → {href}(앵커 없음)")
    check("C-3 내부 링크 대상 파일·앵커 존재", not bad, "; ".join(bad[:4]))
    # A5 링크 규칙(D-6)
    weeks = data["weeks"]
    oldest = site / "week" / weeks[-1]["id"] / "index.html"
    first = [oldest] + ([site / "index.html"] if len(weeks) == 1 else [])
    absent = [f"{page_url(site, f)}" for f in [*first, *(site / "week" / w["id"] / "index.html" for w in weeks), *(site / "topic" / t["id"] / "index.html" for t in data["topics"])] if f not in pages]
    if absent:  # site.json과 site/가 어긋남(예: 발행 중 실패로 한쪽만 바뀜): 트레이스백 대신 실패로 기록
        check("A5 링크 규칙", False, f"data에는 있고 site/에는 없는 페이지: {', '.join(absent[:3])}")
        return False
    ok1 = all("지난 주차" not in "".join(pages[f].text) for f in first)
    ok2 = all(any(h == f'/week/{weeks[i + 1]["id"]}/' for _, _, _, h in pages[site / "week" / w["id"] / "index.html"].links)
              for i, w in enumerate(weeks[:-1]))
    topics = {t["id"]: t for t in data["topics"]}
    bad = []
    for t in data["topics"]:
        p = pages[site / "topic" / t["id"] / "index.html"]
        rel = t.get("relation", {})
        has_follow = any("follow" in c for _, c in p.classes)  # 지난 흐름(details.follow), 이어진 토픽은 링크
        want = rel.get("type") == "follow_up" and rel.get("topic_id") in topics
        if has_follow != want or (want and f'/topic/{rel["topic_id"]}/' not in [h for _, _, _, h in p.links]):
            bad.append(f'{t["id"]} follow={has_follow} 기대={want}')
        wk = next(w for w in weeks if w["id"] == t["week"])
        if any(h.split("/")[2] not in wk["topic_ids"] for h in p.pn):
            bad.append(f'{t["id"]} 이전·다음이 다른 주로 이어짐')
        if t.get("hidden") and (p.pn or t["id"] in wk["topic_ids"] or any(f'/topic/{t["id"]}/' in r for r in pages[site / "week" / wk["id"] / "index.html"].rows)):
            bad.append(f'{t["id"]} 숨긴 토픽이 목록·이전·다음에 있음')
    check("A5 첫 주에 지난 주차 링크 없음, 대상 없는 follow_up은 링크 없음, 이전·다음은 같은 주 안, 숨긴 토픽은 쪽만(목록·이전·다음 0)", ok1 and ok2 and not bad,
          "; ".join(bad[:3]) or ("" if ok1 and ok2 else f"지난 주차 링크 오류 첫 주 {ok1} 나머지 {ok2}"))
    return True


def _check_fonts_css_ops(site, data, pages, files):
    """C-4 외부 요청, A6 글꼴·CSS, C-5·C-7 관리 화면, A7 금지 문구."""
    css_files = sorted((site / "assets").glob("*.css"))
    css = "\n".join(f.read_text(encoding="utf-8") for f in css_files)
    ext = [h for p in pages.values() for tag, rel, _k, h in p.links if tag in ("link", "script", "img", "source") and not is_internal(h)]
    ext += re.findall(r"@import|url\(\s*[\"']?(?:https?:)?//[^)]*", css)
    check("C-4 외부 요청 0: link·script·img·@import·url()에 http 없음(스크립트 규칙은 아래 C-4 두 줄)", not ext, "; ".join(map(str, ext[:3])))
    want = sorted((w, f"Pretendard-{n}.{part}.woff2") for w, n in (("400", "Regular"), ("500", "Medium")) for part in ("core", "rest"))
    got = {f.name.split(".")[0]: sorted((w, x) for face in re.findall(r"@font-face\{[^}]*\}", f.read_text(encoding="utf-8"))
                                      for w in re.findall(r"font-weight:(\d+)", face) for x in re.findall(r'url\("fonts/([^"]+)"\)', face)) for f in css_files}
    names = [f.name for f in css_files]
    googles = [f.name for f in [*files, *css_files] if re.search(r"fonts\.(googleapis|gstatic)", f.read_text(encoding="utf-8"))]
    big = [f.name for f in (site / "assets/fonts").glob("*.woff2") if f.stat().st_size > 160 * 1024]
    check("A6 @font-face = 400·500 × 글꼴 조각(core·rest) 넷(목록·소개 CSS 같은 조각), 파일 존재·조각마다 160KB 이하(전체 글꼴 아님), CSS 파일명에 해시(trendsit·landing 하나씩), Google Fonts 문자열 0",
          set(got) == {"trendsit", "landing"} and all(v == want for v in got.values()) and all((site / "assets/fonts" / f).is_file() for _, f in want) and not big
          and len(names) == 2 and all(re.fullmatch(r"(?:landing|trendsit)\.[0-9a-f]{10}\.css", n) for n in names) and not googles,
          f"faces {got} css {names} 큰 파일 {big} google {googles}")
    # 관리 화면: 조작 요소 0. 공개 화면: button은 popover(주차 시트) 여닫기뿐, 폼 요소 0
    banned = [f"{page_url(site, f)} <{t}>" for f, p in pages.items() for t in OPS_BANNED if p.tags.get(t)
              and (t != "button" or cp.is_admin(site, f) or (None in p.buttons and not cp.is_about(site, f)))]
    banned += [f"{page_url(site, f)} 소개 button {len(p.buttons)}개(다음 장면 단추 하나: 시작 화면엔 스크롤 안내로 보이고 장면 1~4엔 포커스 때만 보임)" for f, p in pages.items() if cp.is_about(site, f) and len(p.buttons) != 1]
    check("C-5 form·input·select·textarea 0, button은 공개 화면의 popover 여닫기(popovertarget)와 소개의 다음 장면 단추 하나뿐(시작 화면 스크롤 안내 = 보임, 장면 1~4 = 포커스 때만), 관리 화면 button 0", not banned, "; ".join(banned[:3]))
    own = [s for s in data_strings(data) if any(w in s for w in FORBIDDEN_TEXT)]
    hits = []
    for f, p in pages.items():
        text = "".join(p.text)
        for s in sorted(own, key=len, reverse=True):  # 브리핑 내용(데이터) 안의 단어는 뺀다: 화면이 만든 문구만 검사
            text = text.replace(s, "")
        hits += [f"{page_url(site, f)} '{w}'" for w in FORBIDDEN_TEXT if w in text]
    check("A7 '동작 안 함'·'예시' 문구 0(사이트 전체, 데이터 본문 제외)", not hits, "; ".join(hits[:3]))
    check("C-7 title 속성 0", not any(p.titles for p in pages.values()))


def _check_s7a_runs(site, data, pages):
    """S7a 5.4: 관리 화면 금칙 문자열(C-4), details 0(C-9), run 1건 글자 칸 300자(C-5), 상태 글자 어휘, D-11 금지 낱말."""
    raw = {f: f.read_text(encoding="utf-8") for f in pages}  # C-4: 생성 HTML 전체
    admin = {f: p for f, p in pages.items() if f.relative_to(site).parts[0] in ("runs", "sources", "keywords")}
    ban = [f"{page_url(site, f)} {m[0]}" for f, t in raw.items() for m in [BANNED.search(t)] if m]
    check("C-4 생성 HTML 전체 금칙 문자열(Traceback·/Users/·data/·.py:·sk-키·Bearer·localhost) 0", not ban, "; ".join(ban[:3]))
    det = [page_url(site, f) for f, p in pages.items() if p.tags.get("details", 0) != p.tags.get("summary", 0)
           or (f not in admin and p.tags.get("details", 0) != sum(1 for tag, cls in p.classes if tag == "details" and {"follow", "vtl"} & set(cls)))]
    check("C-9 <details> 접기는 관리 화면의 긴 표와 공개 상세의 지난 흐름·영상 전체 구간에만, 모두 <summary> 머리(B2, 2026-12-01 개정)", not det, "; ".join(det[:3]))
    long = []
    for f, t in raw.items():
        if f.relative_to(site).parts[0] != "runs" or f.parent.parent.name == "runs":
            continue
        for m in re.finditer(r'<(?:td|dd|li)(?: class="num")?>(.*?)</(?:td|dd|li)>', t, re.S):
            cell = html.unescape(re.sub(r"<[^>]+>", "", m[1]))
            if len(cell) > 300 and "st-d" in t:
                long.append(f"{page_url(site, f)} {len(cell)}자")
    check("C-5 run 1건 글자 칸(table 셀·list 항목·kv 값) 300자 이하", not long, "; ".join(long[:3]))
    states = sorted({s for f, t in raw.items() if f.relative_to(site).parts[0] == "runs" for s in re.findall(r'<span class="state[^"]*">([^<]*)</span>', t)} - STATE_WORDS)
    check("D-11 runs 상태 글자는 한국어 표시 이름(정상·일부 실패·실패·중단·실행 중·발행됨·끝 기록 없음 등)뿐(B1)", not states, ", ".join(states[:5]))
    own = sorted(data_strings(data), key=len, reverse=True)
    hits = []
    for f, p in admin.items():
        if f.relative_to(site).parts[0] != "runs":
            continue
        text = "".join(p.text)
        for x in own:
            text = text.replace(x, "")
        hits += [f"{page_url(site, f)} '{w}'" for w in INTERNAL_WORDS if w in text]
    check("D-11 runs 화면이 만든 글에 내부 이름(DB 칸·설정 파일명·attention·exit≠0 등) 0(데이터 본문 제외, B1)", not hits, "; ".join(hits[:3]))


def static_checks(site, data, pages):
    files = sorted(site.rglob("*.html"))
    if not _check_markup_links(site, data, pages, files):
        return
    _check_fonts_css_ops(site, data, pages, files)
    cp.check_s6_1_content(check, site, data, pages, data_strings, page_url, parse)
    cp.check_scripts(check, site, pages, (SRC / "paper.js").read_text(encoding="utf-8"), page_url, (SRC / "landing.js").read_text(encoding="utf-8"))
    cp.check_public_links(check, site, pages, page_url)
    cp.check_about(check, site, pages, page_url)
    cp.check_detail_figs(check, site, data, page_url)
    cp.check_head_lines(check, site, data, page_url)
    cp.check_radius(check, [SRC / "trendsit.css", SRC / "tokens.css", SRC / "landing.css", SRC.parent / "trendsit" / "admin" / "ui" / "admin.css"])
    _check_s7a_runs(site, data, pages)
    admin = site.parent / "site_admin"
    if admin.is_dir():  # 실행 기록 쪽(관리 영역): 같은 S7a 검사를 그 폴더에
        _check_s7a_runs(admin, data, {f: parse(f) for f in sorted(admin.rglob("*.html"))})


def data_strings(data):
    out = []

    def walk(v):
        if isinstance(v, str):
            out.append(v.replace("==", "").replace("`", ""))
            out.append(html.unescape(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(data)
    return out


def find_playwright():
    """(node, playwright-core 경로). 전역 @playwright/cli에 든 playwright-core를 npm root -g와 nvm 설치 폴더에서 찾는다."""
    roots = []
    if shutil.which("npm"):
        r = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True)
        roots.append(r.stdout.strip())
    roots += glob.glob(str(pathlib.Path.home() / ".nvm/versions/node/*/lib/node_modules"))
    roots.append(str(pathlib.Path.home() / ".local/lib/node_modules"))
    for root in roots:
        pw = pathlib.Path(root) / "@playwright/cli/node_modules/playwright-core"
        node = pathlib.Path(root).parent.parent / "bin" / "node"
        node = str(node) if node.exists() else shutil.which("node")
        if pw.is_dir() and node:
            return node, str(pw)
    return None, None


def pick_pages(data):
    """측정할 페이지: 홈, 토픽 3(제목이 가장 긴 것, 출처 가장 많은 것, 출처 가장 적은 것) + 핵심 수치 1~4개·표·슬라이드·
    영상 구간 토픽 각 1개(있으면, 5.9). 실행 기록은 관리 영역으로 옮겨(12/1) 여기서 재지 않는다. 첫 토픽은 종이(P-1)의 '바로 연 상세'에도 쓴다."""
    ts = [t for t in data["topics"] if not t.get("hidden")]  # 숨긴 토픽은 목록에 없어 종이 흐름(P-1)의 대상이 아니다
    chosen = []
    for key in (lambda t: len(t["title"]), lambda t: len(t["sources"]), lambda t: -len(t["sources"])):
        t = next((t for t in sorted(ts, key=key, reverse=True) if t not in chosen), None)
        if t:
            chosen.append(t)
    for n in (1, 2, 3, 4):
        t = next((t for t in ts if len(t.get("head_tiles") or []) == n and t not in chosen), None)
        if t:
            chosen.append(t)
    for pred in (lambda t: any((s.get("visual") or {}).get("type") == "table" for s in t["sections"]),
                lambda t: any(s.get("slide") for s in t["sections"]),
                lambda t: any(s.get("video_secs") for s in t["sections"])):
        t = next((t for t in ts if pred(t) and t not in chosen), None)
        if t:
            chosen.append(t)
    most = max(ts, key=lambda t: len(t["sources"]))
    pages = [{"name": "home", "path": "/"}]
    pages += [{"name": f'topic {t["id"]}', "path": f'/topic/{t["id"]}/', "topic": True, "longTopic": t is most} for t in chosen]
    return pages


def gate9(g, vh):
    """gate.js 한 건 → 실패한 항목 이름 목록(관문 9의 9항목)."""
    bad = []
    for ok, name in ((g["overflow"] <= 0, "1 가로 넘침"), (g["lowContrastN"] == 0, "2 대비"), (g["bodyTextBadN"] == 0, "3 본문 크기·줄 간격"),
                     (not g["hlMidBreaks"], "4 형광 끊김"), (g["smallRefs"] == 0, "6 인용 누를 영역"), (not g["colorsOff"], "7 토큰 밖 색"),
                     (all(f[1] for f in g["fonts"]), "8 글꼴 로드"), (g["headingSkips"] == 0 and g["titleAttrs"] == 0, "9 제목 단계·title")):
        if not ok:
            bad.append(name)
    return bad


def browser_checks(site, data):
    node, pw = find_playwright()
    if not node:
        check("A8 관문 9 Chromium", False, "playwright-core(전역 @playwright/cli)나 node를 찾지 못함: 브라우저 AC는 건너뛰지 않고 실패로 둔다")
        check("A9 관문 9 WebKit", False, "같은 이유")
        check("A10 동작", False, "같은 이유")
        return
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(type("Q", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *a: None}), directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    pages = pick_pages(data)
    try:
        r = subprocess.run([node, str(SRC / "gate.js"), pw, base, json.dumps(pages), str(SRC / "tokens.css")], capture_output=True, text=True, timeout=2400)   # 2026-12-02: 열 때 아래 띠(P-4)·인용 Chromium이 더해져 10분을 넘음
    finally:
        server.shutdown()
    if r.returncode != 0:
        for n in ("A8 관문 9 Chromium", "A9 관문 9 WebKit", "A10 동작", "P-1 종이", "A-1 소개"):
            check(n, False, f"gate.js 실패(종료 {r.returncode}): {r.stderr.strip()[-300:]}")
        return
    out = json.loads(r.stdout)
    for name, eng, aid in (("chromium", "Chromium 375·768·1280", "A8"), ("webkit", "WebKit 375(모바일·터치)·1280", "A9")):
        bad = []
        for e in (x for x in out["gates"] if x["browser"] == name):
            g = e["gate"]
            miss = gate9(g, 812)
            if e["topic"] and e["vw"] == 375 and not (g["pointsTop"] is not None and g["pointsTop"] < 812):
                miss.append(f'5 본문 시작(머리 타일·첫 절)이 첫 화면 밖({g["pointsTop"]})')
            if e["vw"] == 1280 and g["rtWrapBad"]:
                miss.append(f'1280에서 .rt 셀 줄바꿈 {g["rtWrapBad"]}건(S7a)')
            for k, m in (("cmptOverflowBad", "표(.cmpt-wrap)가 자신만 가로 스크롤하지 않음(5.9)"), ("imgBad", "이미지 로드 실패(naturalWidth 0)(5.9)"), ("rtOverlapBad", "375에서 .rt 셀 글자 겹침 쌍(S7a)")):
                miss += [f"{m} {g[k]}건"] if g[k] else []
            if g["tileOverflowBad"]:   # 2026-12-01: 375만 → 모든 폭(1280 옆 열도 좁다)
                miss.append(f'{e["vw"]}에서 타일 글자 잘림 {g["tileOverflowBad"]}건(5.9)')
            bad += [f'{e["vw"]} {e["page"]}: {m}' for m in miss]
        n = sum(x["browser"] == name for x in out["gates"])
        extra = ""
        if name == "webkit":
            t = out["touch"]
            if not (t["hash"] == t["href"] and t["target"]):
                bad.append(f'터치: 375에서 인용 번호를 눌러도 출처 목록으로 이동하지 않음({t})')
            extra = f", 터치 {t['href']} → {t['hash']}"
        check(f"{aid} 관문 9 {eng}: 페이지·화면 {n}건 × 9항목", not bad, "; ".join(bad[:5]) or f"전부 통과{extra}")
    check("C-4 브라우저가 낸 요청이 모두 같은 서버(외부 요청 0)", not out["external"], "; ".join(out["external"][:3]))
    b = out["behavior"]
    sd = b.get("side") or {}
    problems = [m for ok, m in (
        (b.get("cites", 0) >= 2, "인용이 2개 미만"), (b.get("early") is False, "툴팁이 0.15초 전에 보임"), (b.get("shown"), "0.15초 뒤에 안 보임"),
        (b.get("lingers"), "벗어나자마자 닫힘(0.6초 유지 아님)"), (b.get("closed"), "1초 뒤에도 안 닫힘"), (b.get("only") == [b.get("expectOnly")], f'동시에 하나가 아님 {b.get("only")} 기대 {b.get("expectOnly")}'),
        (sd.get("topTop") == 0 and sd.get("backVisible") and sd.get("sideTop", 1e9) < sd.get("h", 0) and sd.get("sideBottom", -1) > 0, f"스크롤 1400에서 머리·옆 열이 화면 밖({sd})"),
        (b["wide"] == {"topics": "visible", "repos": "visible"}, f'1280 두 판 {b["wide"]}'),
        (b["tabDefault"] == {"topics": "visible", "repos": "hidden"}, f'기본 탭 {b["tabDefault"]}'),
        (b["tabRepos"] == {"topics": "hidden", "repos": "visible"}, f'#repos 탭 {b["tabRepos"]}'),
        (b["tabClick"] == {"topics": "hidden", "repos": "visible"}, f'탭 클릭 {b["tabClick"]}'),
        (b["tabScroll"]["diff"] <= 1, f'두 탭의 scrollY 차 {b["tabScroll"]["diff"]}px(C-10)'),
        (b["tabScroll"]["keep"]["y"] == 60 and b["tabScroll"]["keep"]["grew"] == 0, f'스크롤 60에서 탭: scrollY {b["tabScroll"]["keep"]["y"]}, 기록 +{b["tabScroll"]["keep"]["grew"]}'),
        (b["tabScroll"]["topics"]["navTop"] >= 0 and b["tabScroll"]["repos"]["navTop"] >= 0,
         f'탭 이동 뒤 머리가 화면 밖(D-40) {b["tabScroll"]}')) if not ok]
    check("A10 동작(Chromium): 툴팁 0.15초 뒤·0.6초 유지·1초 뒤 닫힘·동시에 하나(1280), 색인 탭(375 기본·#repos·클릭, 1280 두 판), 상세 머리·옆 열 따라옴(1280)", not problems, "; ".join(problems))
    _check_mobile_tab_scroll(out["tabScrollMobile"])
    cp.judge_paper(check, out["paper"])
    cp.judge_band(check, out["paper"].get("band"))
    cp.judge_close(check, out["paper"].get("close"))
    cp.judge_srcflash(check, out["paper"].get("srcFlash"))
    cp.judge_about(check, out["about"])
    cp.judge_about_ctl(check, out["about"].get("ctl"))


def _check_mobile_tab_scroll(tm):
    mobile_problems = [m for ok, m in (
        (tm["keep"]["y"] == 60 and tm["keep"]["grew"] == 0, f'스크롤 60에서 탭: scrollY {tm["keep"]["y"]}, 기록 +{tm["keep"]["grew"]}(WebKit 375)'),
        (tm["diff"] <= 1, f'두 탭의 scrollY 차 {tm["diff"]}px(C-10, WebKit 375)'),
        (tm["topics"]["navTop"] >= 0 and tm["repos"]["navTop"] >= 0, f'탭 이동 뒤 머리가 화면 밖(D-40, WebKit 375) {tm}')) if not ok]
    check("A10 동작(WebKit 375): 탭 클릭 scrollY 차 1px 이하·머리 안 가려짐(5.9), 내려 둔 채 탭 = 스크롤 그대로·기록 안 쌓임", not mobile_problems, "; ".join(mobile_problems))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", action="store_true", help="픽스처를 임시 폴더에 빌드해서 검사")
    ap.add_argument("--site", default=str(ROOT / "site"))
    ap.add_argument("--data", default=str(ROOT / "data" / "site.json"))
    a = ap.parse_args()
    tmp = None
    site, data_path = pathlib.Path(a.site), pathlib.Path(a.data)
    if a.fixture:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="check-site-"))
        site, data_path = tmp / "site", FIXTURE
        r = subprocess.run([sys.executable, str(SRC / "build.py"), "--data", str(FIXTURE), "--out", str(site)], capture_output=True, text=True)
        check("픽스처 빌드", r.returncode == 0 and site.is_dir(), (r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else "")
    try:
        if not site.is_dir() or not data_path.is_file():
            check("검사 대상", False, f"{site} 또는 {data_path} 없음")
        else:
            data = json.loads(data_path.read_text(encoding="utf-8"))
            size = data_path.stat().st_size
            check("C-6 site.json 크기 3MB 이하", size <= MAX_SITE_JSON, f"{size / 1024:.0f}KB")
            pages = {f: parse(f) for f in sorted(site.rglob("*.html"))}
            for step in (lambda: static_checks(site, data, pages), lambda: browser_checks(site, data)):
                try:
                    step()
                except Exception as e:  # noqa: BLE001 - 어긋난 입력에서도 트레이스백 대신 실패 목록으로
                    check("검사 실행", False, f"{type(e).__name__}: {e}")
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} 통과")
    for name, _, detail in failed:
        print(f"실패: {name}  ({detail})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
