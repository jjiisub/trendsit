# TrendsIT 사이트 검증 중 공개 화면 쪽(2026-12-01 종이 디자인 이식에서 check.py를 나눔: check.py 줄 수 상한 480).
# check.py가 불러 쓴다. 판정 결과는 check.py의 check()로 기록한다(같은 PASS/FAIL 줄).
#  - C-4 스크립트 규칙(새): 공개 쪽은 빌드가 넣은 인라인 스크립트(paper.js) 하나만, src 있는 script 0, 다른 출처로 가는 요청 문자열 0, 관리 화면은 script 0.
#    소개(/about/)만 예외로 landing.js 하나(인라인, 해시 일치, 요청 통로 0)
#  - 공개 화면에서 관리 화면(소스·키워드·실행 기록)으로 가는 링크 0
#  - S6-1 5.9 내용 검사(옛 섹션 제목, 슬라이드 img, 핵심 수치 자식 수, C-9 공개 표시, &t= 시점 링크)
#  - 목록 위에 뜨는 종이(gate.js paperAll) 판정
import functools
import hashlib
import re

ADMIN = ("runs", "sources", "keywords")
# 스크립트 안에 있으면 안 되는 것: 다른 출처 주소·동적 코드·다른 통로의 요청. fetch는 같은 출처의 /topic/<id>/만(url() 한 곳)
SCRIPT_BANNED = re.compile(r"https?:|//[a-z0-9.-]+\.[a-z]{2,}/|\beval\(|new Function|import\(|XMLHttpRequest|sendBeacon|WebSocket|EventSource|Worker\(|document\.write")


def is_admin(site, f):
    return f.relative_to(site).parts[0] in ADMIN


def is_about(site, f):
    return f.relative_to(site).as_posix() == "about/index.html"


def check_scripts(check, site, pages, script_src, page_url, landing_src):
    """C-4(2026-12-01 개정, 'script 0' → 허용 조건): 공개 쪽 script는 인라인 하나(내용 = paper.js, 해시 비교)이고 주차 목록·상세에만.
    소개(/about/)는 landing.js 하나(해시 비교, 소개 쪽에만). src 있는 script 0, 관리 화면 script 0,
    스크립트 글에 다른 출처 주소·eval·다른 요청 통로 0, paper.js의 fetch는 url() 한 곳뿐, landing.js는 fetch 0."""
    want = hashlib.sha256(script_src.encode()).hexdigest()
    want_a = hashlib.sha256(landing_src.encode()).hexdigest()
    bad = []
    for f, p in pages.items():
        u = page_url(site, f)
        if any(src for src, _ in p.scripts):
            bad.append(f"{u} src 있는 script")
        if is_admin(site, f):
            bad += [f"{u} 관리 화면 script {len(p.scripts)}"] if p.scripts else []
            continue
        paper = re.fullmatch(r"index\.html|(?:week|topic)/[^/]+/index\.html", f.relative_to(site).as_posix())
        if len(p.scripts) != (1 if paper or is_about(site, f) else 0):
            bad.append(f"{u} script {len(p.scripts)}개(주차 목록·상세·소개는 1, 나머지 0)")
        k, name = (want_a, "landing.js") if is_about(site, f) else (want, "paper.js")
        bad += [f"{u} 인라인 script가 {name}와 다름" for _, text in p.scripts if hashlib.sha256(text.encode()).hexdigest() != k]
    hits = SCRIPT_BANNED.findall(script_src) + SCRIPT_BANNED.findall(landing_src)
    fetches = re.findall(r"\bfetch\((.*?)\)\.then", script_src)
    about = site / "about" / "index.html"
    check("C-4 공개 쪽 script = 빌드가 넣은 인라인 하나(주차 목록·상세 = paper.js, 소개 = landing.js, 해시 일치), src 있는 script 0, 관리 화면 script 0",
          not bad and about in pages, "; ".join(bad[:3]) or f"paper {want[:12]} landing {want_a[:12]}")
    check("C-4 스크립트 글: 다른 출처 주소·eval·XHR·beacon·소켓·워커 0, fetch는 paper.js의 같은 출처 상세 주소(url(s)) 한 곳, landing.js는 fetch 0",
          not hits and fetches == ["url(s)"] and "fetch(" not in landing_src, f"금지 {hits[:3]} fetch {fetches}")


def check_public_links(check, site, pages, page_url):
    """공개 화면(주차 목록·상세·전체 주차·404)에서 관리 화면으로 가는 링크 0(2026-12-01: 소스·키워드·실행 기록은 관리 영역으로)."""
    bad = [f"{page_url(site, f)} → {h}" for f, p in pages.items() if not is_admin(site, f)
           for _tag, _rel, k, h in p.links if k == "href" and re.match(r"/(runs|sources|keywords)/", h)]
    # 관리(/admin/)로 가는 링크는 주차 목록 머리의 홈 화면 앱 전용 하나만(12/2: 앱에서는 주소를 칠 수 없음). 보이지 않음은 gate.js(P-2 adm)가 계산된 값으로 본다
    for f, p in pages.items():
        if is_admin(site, f):
            continue
        n = sum(1 for _t, _r, k, h in p.links if k == "href" and h.startswith("/admin"))
        lst = re.fullmatch(r"index\.html|week/[^/]+/index\.html", f.relative_to(site).as_posix())
        ok = f.read_text(encoding="utf-8").count('<a class="intro to-adm" href="/admin/">') == 1 and n == 1 if lst else n == 0
        bad += [] if ok else [f"{page_url(site, f)} 관리 링크 {n}개"]
    check("공개 화면에서 소스·키워드·실행 기록 링크 0(옛 주소는 /로 보냄), 관리(/admin/) 링크는 주차 목록 머리의 홈 화면 앱 전용(.to-adm) 하나만", not bad, "; ".join(bad[:3]))
    rows = [f"{page_url(site, f)} {h}" for f, p in pages.items() if not is_admin(site, f) for h in p.rows if not re.fullmatch(r"/topic/[\w-]+/", h or "")]
    n = sum(len(p.rows) for p in pages.values())
    check("스크립트가 꺼져도 모든 토픽 행이 그 상세로 가는 링크(a.row href=/topic/<id>/)", n > 0 and not rows, "; ".join(rows[:3]) or f"행 {n}개")


def check_s6_1_content(check, site, data, pages, data_strings, page_url, parse):
    """S6-1 5.9: 옛 섹션 제목·h3.src-g, 슬라이드 img, 핵심 수치(.figs) 자식 수, C-9 .chk 수, &t= 링크."""
    all_data = sorted(data_strings(data), key=len, reverse=True)
    old_titles = []
    for f, p in pages.items():  # 브리핑 쪽만(관리 화면은 데이터 줄 글의 낱말을 화면 이름으로 바꿔 내므로 데이터 본문 빼기가 맞지 않음, B1)
        if is_admin(site, f):
            continue
        text = functools.reduce(lambda a, x: a.replace(x, ""), all_data, "".join(p.text))
        old_titles += [f"{page_url(site, f)} '{w}'" for w in ("개요", "핵심 포인트", "핵심 개념", "소스별로 더한 것") if w in text]
    src_g = [page_url(site, f) for f, p in pages.items() if any(c == "src-g" for _, cls in p.classes for c in cls)]
    check("A9 옛 섹션 제목(개요·핵심 포인트·핵심 개념·소스별로 더한 것) 0, h3.src-g 0", not old_titles and not src_g,
          "; ".join((old_titles + src_g)[:3]))
    bad_img = []
    for f, p in pages.items():
        for tag, _rel, k, href in p.links:
            if tag == "img" and k == "src":
                if not href.startswith("/assets/slides/"):
                    bad_img.append(f"{page_url(site, f)} img src {href}")
                elif not (site / href.lstrip("/")).is_file():
                    bad_img.append(f"{page_url(site, f)} img 파일 없음 {href}")
    check("A9 슬라이드 img src는 /assets/slides/뿐이고 파일 존재", not bad_img, "; ".join(bad_img[:3]))
    bad_tiles = [f"{page_url(site, f)} .figs n{n} 실제 {cnt}개" for f, p in pages.items() for n, cnt in p.tiles
                 if n is None or not 1 <= int(n) <= 5 or int(n) != cnt]   # 2026-12-02: glance 줄을 합쳐 5줄까지(head_tiles는 여전히 4까지)
    check("A9 핵심 수치(.figs) 자식 수 1~5와 n{k} 클래스 일치", not bad_tiles, "; ".join(bad_tiles[:3]))
    bad_chk, bad_t = [], []
    for t in data["topics"]:
        f = site / "topic" / t["id"] / "index.html"
        if f not in pages:
            continue
        recs = (t.get("check_admin") or {}).get("records") or []
        pub = any(r.get("origin") == "critic_fail" or (r.get("origin") == "critic" and r.get("still_present")
                  and r.get("type") in ("number_mismatch", "unsupported", "overclaim")) for r in recs)
        got = sum(1 for _, cls in pages[f].classes if "chk" in cls)
        unchk = sum(1 for _, cls in pages[f].classes if "unchk" in cls)
        if got != len(t.get("checks") or []) or unchk != int(bool(t.get("critic_failed"))) or pub != bool(t.get("has_check")):
            bad_chk.append(f"{t['id']} .chk={got}/{len(t.get('checks') or [])} 머리 줄={unchk} 공개 조건={pub} has_check={t.get('has_check')}")
        vids = [s["url"] for s in t["sources"] if s["channel"] == "video" and s.get("url")]
        bad_t += [f"{t['id']} {h}" for h in pages[f].timeline_links if "&t=" in h and not any(h.startswith(u) for u in vids)]
    check("C-9 공개 표시(.chk) 수 = 공개 위치 수, 머리 줄 = critic_failed, has_check = 공개 조건(검수자 사실 지적이 최종판에 남음·검수 실패)",
          not bad_chk, "; ".join(bad_chk[:3]))
    words = [f"{page_url(site, f)} '{w}'" for f, p in pages.items() if not is_admin(site, f)
             for w in ("확인 필요", "확인할 것", "검수", "읽기 약", "마지막 갱신", "로컬 AI") if w in functools.reduce(lambda a, x: a.replace(x, ""), all_data, "".join(p.text))]
    check("C-9 공개 쪽에 '확인 필요'·'확인할 것'·'검수'·읽는 시간·'마지막 갱신'·'로컬 AI' 0(데이터 본문 제외, 2026-11-30 (b))", not words, "; ".join(words[:3]))
    check("A9 &t= 시점 링크(.vs·.vtl·.simg 안)는 그 토픽 영상 출처 URL로 시작", not bad_t, "; ".join(bad_t[:3]))


def judge_paper(check, out):
    """gate.js paperAll 결과 판정(WebKit 390·834·1280). 시안 M의 실측 항목과 같은 것: 열기(주소·종이·제목) → 뒤로(scrollY 불변),
    스크롤한 뒤 열고 손으로 닫기(scrollY 불변), 다음 n번 뒤 뒤로 한 번 = 목록, PC 바깥·× / 터치 손잡이 탭으로는 안 닫힘, 앞으로·새로고침,
    주차 시트 닫기(scrollY 불변), 넓은 화면은 종이를 스크롤해도 바깥 배경 유지, 바로 연 상세(온전한 문서, Esc → 그 주 목록의 그 행), 넘침 0, 스크립트 오류 0, 느린 망 빈 종이, 실패 시 이동, 움직임 줄임, 스크립트 끔."""
    bad = []
    for w, r in out["flows"].items():
        want = lambda st, path: st["path"] == path and not st["ov"]  # noqa: E731
        opened = lambda st, row: st["ov"] and row["href"].endswith(st["path"]) and st["title"] == row["title"] and st["up"]  # noqa: E731
        home = r["home0"]["path"]
        for ok, m in ((opened(r["open"], r["row"]), f"열기 {r['open']}"), (want(r["back"], home) and r["back"]["y"] == r["home0"]["y"], f"뒤로 {r['back']}"),
                      (opened(r["open2"], r["row2"]), "스크롤 뒤 열기"), (want(r["closed2"], home) and r["closed2"]["y"] == r["before"]["y"], f"손으로 닫은 뒤 scrollY {r['before']['y']}→{r['closed2']['y']}"),
                      (len(r["nexts"]) == 2 and all(s["ov"] and s["path"] != r["open3"]["path"] for s in r["nexts"]), f"다음 2번 {[s['path'] for s in r['nexts']]}"),
                      (want(r["afterNextBack"], home), f"다음 뒤 뒤로 한 번 = 목록 {r['afterNextBack']}"),
                      (r["forward"]["ov"], "앞으로 = 다시 뜸"), (r["reload"]["direct"] and r["reload"]["srcs"] and not r["reload"]["ov"], "새로고침 = 온전한 상세"),
                      (r["sheetOpen"] and not r["sheetClosed"]["open"] and r["sheetClosed"]["y"] == r["sheetBefore"], f"주차 시트 {r['sheetClosed']}"),
                      (r["direct"]["paper"] and r["directEsc"] == r["direct"]["back"], f"바로 연 상세 Esc → {r['directEsc']}"),
                      (max(r["open"]["overflow"], r["home0"]["overflow"], r["direct"]["overflow"]) <= 0, "가로 넘침"), (not r["errs"], f"스크립트 오류 {r['errs'][:2]}")):
            if not ok:
                bad.append(f"{w}: {m}")
        # 모든 폭(2026-12-01): 종이 스크롤 0·600·끝에서 얼린 목록이 화면에 고정(위치 같음). 넓은 화면은 종이 바깥 세 점이 어둠막이고 목록이 화면을 다 덮음,
        # 폰은 스크롤 0에서 위 틈이 어둠막이고 화면 아래 가장자리에 고정 요소가 닿지 않음(사파리 아래 막대 = 종이색 조건)
        bgs = r.get("bg") or []
        bad += [f"{w}: 종이를 스크롤하면 뒤 목록이 움직임 {[(b['y'], b['listTop'], b['pos']) for b in bgs]}"] if len(bgs) < 3 or len({b["listTop"] for b in bgs}) != 1 or any(b["pos"] != "fixed" for b in bgs) else []
        for i, b in enumerate(bgs):
            if b["wide"] and not (all(b["scrim"]) and b["listCovers"]):
                bad.append(f"{w}: 종이 스크롤 {b['y']}에서 바깥 배경이 빠짐 {b}")
            if not b["wide"] and (not b["bottomFree"] or (i == 0 and not all(b["scrim"]))):
                bad.append(f"{w}: 종이 스크롤 {b['y']}에서 위 틈 어둠막 {b['scrim']}·아래 가장자리 비움 {b['bottomFree']}")
            if not b["wide"] and i == 0 and b.get("rubber", 0) < 150:
                bad.append(f"{w}: 맨 위 고무줄 자리를 목록·어둠막이 종이 윗변 아래 {b.get('rubber')}px만 덮음(150 이상)")
        bad += [f"{w}: {m}" for ok, m in ((want(r["outside"], home), "바깥 누르기로 안 닫힘"), (want(r["escClose"], home), "Esc로 안 닫힘"),
                                         (r.get("pinJump", 99) <= 2, f"스크롤 400에서 열 때 뒤 목록이 {r.get('pinJump')}px 튐"),
                                         (r.get("pinStuck") is None or abs(r["pinStuck"] - 72) <= 2, f"스크롤 400에서 토픽 판이 붙어 있지 않음({r.get('pinStuck')}) — 튐 검사 조건이 안 만들어짐")) if not ok]
        # 주차 시트: 닫은 뒤 인라인 전환이 남지 않고(다시 열어도 올라옴), Esc는 내려가는 전환을 거친 뒤 닫힘
        bad += [f"{w}: 시트 {m}" for ok, m in ((not r["sheetStyle"], f"닫은 뒤 인라인 스타일 남음 '{r['sheetStyle']}'"),
                                              (r["sheetReopen"]["open"] and r["sheetReopen"]["anim"], f"다시 열 때 움직임 없음 {r['sheetReopen']}"),
                                              (r["sheetDown"]["stillOpen"] and "transform" in r["sheetDown"]["anim"] and not r["sheetDownEnd"], f"Esc 닫기가 내려가지 않음 {r['sheetDown']} 끝 {r['sheetDownEnd']}")) if not ok]
        if w == "1280":
            bad += [f"1280: {m}" for ok, m in ((want(r["xClose"], home), "×로 안 닫힘"),) if not ok]
        else:
            bad += [f"{w}: {m}" for ok, m in ((r["gripTap"]["ov"], "손잡이 탭으로 닫힘"), (want(r["gripBack"], home), "손잡이 뒤 뒤로")) if not ok]
    check("P-1 종이(WebKit 390·834·1280, 폭마다 같은 항목): 열기·뒤로·손으로 닫기 scrollY 불변, 다음 2번 뒤 뒤로 한 번 = 목록, 바깥·Esc 닫기, ×(마우스)/손잡이 탭 안 닫힘(터치), 앞으로·새로고침, "
          "시트(닫기 scrollY·다시 열기 움직임·Esc 내려감), 스크롤 400에서 열 때 뒤 목록 튐 0, 배경 고정(스크롤 0·600·끝, 폰은 아래 가장자리 비움), 바로 연 상세, 넘침 0, 오류 0",
          not bad, "; ".join(bad[:4]) or "; ".join(f"{w} 닫기 {r['before']['y']}→{r['closed2']['y']}" for w, r in out["flows"].items()))
    e = out["edge"]
    bad = [m for ok, m in ((e["slowEarly"]["sk"] and e["slowEarly"]["title"] == e["slowRow"], f"느린 망: 빈 종이 {e['slowEarly']}"), (not e["slowLate"]["sk"] and e["slowLate"]["ov"], "느린 망: 채워지지 않음"),
                           (e["fail"]["want"].endswith(e["fail"]["path"]) and e["fail"]["paper"], f"가져오기 실패 → 이동 {e['fail']}"),
                           (e["rmOpen"]["ov"] and e["rmBack"]["y"] == e["rmBefore"] and not e["rmBack"]["ov"], f"움직임 줄임 {e['rmBack']}"),
                           (e["nojs"]["path"] == e["nojs"]["want"] and e["nojs"]["paper"] and e["nojs"]["rowsAllLinks"] and e["nojs"]["sheet"], f"스크립트 끔 {e['nojs']}")) if not ok]
    a = e.get("adm") or {}
    check("P-2 adm 관리 링크(.to-adm): 일반 브라우저에서 계산된 display none·탭 순서 밖, (display-mode: standalone) 규칙에서만 보임, 주소는 사이트 루트 /admin/(WebKit 390·1280)",
          bool(a) and all(r["display"] == "none" and not r["tab"] and r["sa"] not in ("", "none") and r["href"] == "/admin/" for r in a.values()), str(a)[:300])
    f = e.get("flyH") or {}
    check("P-2 넓은 화면(1280×3200) 올라오는 층의 종이 높이 = 앉은 뒤 높이(짧은 글이 아래까지 늘었다 줄지 않음, R25)",
          bool(f.get("fly")) and f["fly"]["fly"] and not f["sat"]["fly"] and f["fly"]["h"] == f["sat"]["h"], str(f))
    check("P-2 종이 가장자리(WebKit 390): 느린 망 빈 종이 → 채움, 가져오기 실패 → 그 문서로 이동, 움직임 줄임 scrollY 불변, 스크립트 끔 = 행 링크·시트 popover",
          not bad, "; ".join(bad))
    judge_cite(check, out)


def judge_cite(check, out):
    """gate.js citeHit 결과(WebKit·Chromium 390·834·1280): 인용 번호 배지·누를 영역(P-3)."""
    c, bad = {**{f"{w}": a for w, a in (out.get("cite") or {}).items()}, **{f"{w} Chromium": a for w, a in (out.get("citeCr") or {}).items()}}, []
    for w, a in c.items():
        touch = not w.startswith("1280")
        for ok, m in ((a["refs"] > 0, "인용 번호 없음"), (a["ratioMax"] <= 1.25, f"배지 높이가 글자의 {a['ratioMax']}배(1.25 넘음)"),
                      (a["hit"] == (44 if touch else 28), f"누를 영역 목표 {a['hit']}"), (a["hitMinSolo"] >= a["hit"] - 2, f"혼자 있는 번호(칸 밖)의 누를 가로폭 최소 {a['hitMinSolo']}"),
                      (a["hitMin"] >= 24, f"누를 폭 최소 {a['hitMin']}(붙은 번호·위아래 줄 포함)"), (not a["wrong"], f"엉뚱한 번호 {a['wrong']}"),
                      (not a["widen"], f"줄 간격 벌어짐 {a['widen']}"), (a["overflow"] <= 0, f"가로 넘침 {a['overflow']}"), (not a.get("outCell"), f"누를 영역이 칸 밖 {a.get('outCell')}")):
            if not ok:
                bad.append(f"{w}: {m}")
    check("P-3 인용 번호(WebKit·Chromium 390·834·1280): 배지 ≤ 글자 1.25배, 누를 영역 터치 44·마우스 28(칸 밖 혼자 있는 번호 전폭, 붙은 번호·위아래 줄·칸 안 번호도 24 이상), 엉뚱한 번호 0, 줄 간격 벌어짐 0, 칸(수치 라벨·사건 글) 밖 0, 넘침 0",
          bool(c) and not bad, "; ".join(bad[:4]) or "; ".join(f"{w}: 번호 {a['refs']}·배지 {a['ratioMax']}배·최소 {a['hitMin']}px" for w, a in c.items()))


def judge_band(check, band):
    """gate.js paperBands 결과(WebKit·Chromium × 390×844·390×950·834·1280 × 스크롤 0·400·끝): 올라오는 층이 fixed 아님·화면 아래 150px 넘게 덮음,
    시간축 40ms마다 아래 120px 띠의 종이 윗변 아래 줄이 종이색, 시작 때 종이가 아직 아래(확 뜨지 않음)·윗변이 줄곧 올라감, 교체 뒤 띠 종이색·바탕/theme-color 종이색."""
    bad = [f"{r['browser']} {r['w']}x{r['h']} 스크롤 {r['where']}: {m}" for r in band or [] for m in r["bad"]]
    check("P-4 열 때 화면 아래 띠(WebKit·Chromium 390×844·390×950·834·1280 × 스크롤 0·400·끝, 시간축 40ms): 올라오는 층은 fixed 아님·아래 150px 넘게, 띠는 종이색, 시작 때 종이는 아래(확 뜨지 않음), 교체 뒤 띠·바탕·theme-color 종이색",
          bool(band) and not bad, "; ".join(bad[:4]) or f"{len(band)}경우 × 시점 {sum(r['frames'] for r in band)}")


def judge_close(check, close):
    """gate.js paperCloses 결과(WebKit 390·834·1280 끌기·Esc·뒤로·바깥(·×), Chromium 같은 폭 끌기 제외 × 종이 스크롤 0·400, 시간축 40ms):
    닫는 동안 화면 아래 40px에 닿는 fixed 요소 0(아이폰 사파리가 그 바탕색으로 아래 막대 띠를 칠하는 조건, 2026-12-02 실기 녹화), 닫기 시작 때 뒤 목록 그대로,
    끝 시점에 종이 윗변이 큰 뷰포트 + 40 아래(innerHeight를 작게 속인 아이폰 경우 포함)·마지막 40ms도 평균 속도의 절반 넘게·어둠막 0, 닫힌 직후 행 자리 그대로·fixed 0·바탕/theme-color 목록 쪽, 닫는 동안 theme-color 목록 쪽, scrollY 그대로."""
    bad = [f"{r['browser']} {r['w']} {r['how']} 스크롤 {r['where']}: {m}" for r in close or [] for m in r["bad"]]
    check("P-5 닫을 때 화면 아래(WebKit·Chromium 390·834·1280 × 끌기·Esc·뒤로·바깥·× × 종이 스크롤 0·400, 시간축 40ms): 아래 가장자리에 닿는 fixed 0, 뒤 목록 튐 0, 끝에 종이 큰 뷰포트+40 밖·끝까지 같은 흐름, 닫힌 직후 그대로·theme-color 목록",
          bool(close) and not bad, "; ".join(bad[:4]) or f"{len(close)}경우 × 시점 {sum(r['frames'] for r in close)}")


def judge_srcflash(check, rs):
    """gate.js srcFlash 결과: 근거 번호로 도착한 출처가 형광(accent-soft)에서 원래로 1.5~2초, 다시 누르면 다시 칠함(띄운 종이·바로 연 상세, WebKit·Chromium 390·834·1280),
    움직임 줄임 = 칠한 채 움직임 없음, 스크립트 끔 = CSS만으로 칠했다 돌아옴(390)."""
    soft, bad = "rgb(225, 229, 204)", []
    for r in rs or []:
        k, f = f"{r['browser']} {r['w']} {r['mode']}", r.get("first")
        if not f or r["hash"] != r["want"]:
            bad.append(f"{k}: 출처로 이동 안 함 {r['hash']}→{f}")
            continue
        if r["mode"] == "rm":
            if f["anim"] or f["bg"] != soft:
                bad.append(f"{k}: 움직임 줄임 {f}")
            continue
        if not (f["anim"] and 1500 <= f["dur"] <= 2000 and f["b0"] == soft and f["b1"] not in (soft,) and f["bm"] not in (soft, f["b1"])):
            bad.append(f"{k}: 칠했다 돌아옴 아님 {f}")
        if r["mode"] != "nojs":
            a = r.get("again") or {}
            if r.get("settled") not in ("rgba(0, 0, 0, 0)", "transparent") or not (a.get("anim") and a.get("t0", 1e9) < 600):
                bad.append(f"{k}: 다시 누름 {a}·가라앉은 뒤 {r.get('settled')}")
            v = r.get("againView") or {}
            if not v.get("in") or v.get("len") != r.get("len1") or v.get("hash") != r["want"]:
                bad.append(f"{k}: 같은 번호 다시 누름 → 출처 화면 밖이거나 기록 늘어남 {v}(기록 {r.get('len1')})")
    check("P-6 근거 번호 → 출처 형광이 1.5~2초에 원래로, 다시 누르면 출처로 다시 가서 다시 칠함·기록 그대로(WebKit·Chromium 390·834·1280 띄운 종이·바로 연 상세, 움직임 줄임 = 칠한 채, 스크립트 끔 = CSS만)",
          bool(rs) and not bad, "; ".join(bad[:4]) or f"{len(rs)}경우")


def check_about(check, site, pages, page_url):
    """소개(/about/, 2026-12-01 랜딩 이식): 기본 주소 /는 최신 주차 목록 그대로, 주차 목록 머리마다 '소개' 링크 하나,
    소개의 목록 길(바로 목록·끝 장면·액자)은 모두 /, 액자 iframe은 스크립트가 채움(src 없음), 홈 화면 앱 start_url = /."""
    about, home = site / "about" / "index.html", site / "index.html"
    lists = [f for f in pages if re.fullmatch(r"index\.html|week/[^/]+/index\.html", f.relative_to(site).as_posix())]
    bad = [] if about in pages else ["about/index.html 없음"]
    bad += [f"{page_url(site, f)} 소개 링크 {n}개" for f in lists if (n := sum(1 for t, _r, k, h in pages[f].links if t == "a" and h == "/about/")) != 1]
    if about in pages:
        p, text = pages[about], about.read_text(encoding="utf-8")
        hrefs = {h for t, _r, k, h in p.links if t == "a"}
        bad += [f"소개 링크 {sorted(hrefs)}"] if hrefs - {"/", *(f"#s{i}" for i in range(0, 6))} or "/" not in hrefs else []
        bad += ["소개 iframe에 src(스크립트가 채워야 함) 또는 iframe 수 ≠ 1"] if len(re.findall(r"<iframe(?![^>]*\bsrc=)", text)) != 1 or "<iframe" in text.replace("<iframe", "", 1) else []
    bad += ["/가 주차 목록이 아님"] if home not in pages or "home-desk" not in home.read_text(encoding="utf-8") else []
    man = (site / "manifest.webmanifest").read_text(encoding="utf-8") if (site / "manifest.webmanifest").is_file() else ""
    bad += [] if re.search(r'"start_url":\s*"/"', man) else ["manifest start_url ≠ /"]
    check("A-0 소개(/about/) 있음, 기본 주소 / = 최신 주차 목록, 주차 목록마다 '소개' 링크 하나, 소개의 목록 길은 모두 /, 액자 iframe은 비어 있음(스크립트가 채움), manifest start_url = /",
          not bad, "; ".join(bad[:3]))


def judge_about(check, out):
    """gate_about.js 결과 판정(WebKit). A-1 넘기기·끝·복귀, A-2 배치·끝 상태 픽셀·스크립트 끔·움직임 줄임."""
    t, d, e, lst = out["touch"], out["desk"], out["edge"], out["list"]
    is_list = lambda s: s["path"] == lst and s["list"] and not s["about"]  # noqa: E731
    bad = [m for ok, m in (
        (t["start"]["cur"] == 0 and t["start"]["s"] == "0", f"시작 화면 = 장면 0 {t['start']}"), (t["prevented"] and t["seq"] == [1, 2, 3, 4, 5], f"밀기로 0 → 5 {t['seq']}"),
        (t["frame"]["path"] == lst and t["frame"]["list"] and t["frame"]["pe"] == "none", f"액자 = 같은 출처 실제 목록(누를 수 없음) {t['frame']}"),
        (t["fastNow"] == 2 and t["fastAfter"] == 2, f"빠른 네 번 밀기 = 한 장면 {t['fastNow']}→{t['fastAfter']}"),
        (t["at70After"] == 4, f"70%에서 다시 밀기 = 다음 장면 줄 세움 {t['at70After']}"), (t["up"] == 3 and t["tiny"] == 3, f"위로 밀기 {t['up']}, 14px {t['tiny']}"),
        (is_list(t["end"]) and t["vt"], f"끝에서 목록 문서(전환 {t['vt']}) {t['end']}"), (is_list(t["listTop"]), f"목록에서 위로 {t['listTop']}"),
        (t["back"]["cur"] == 5 and t["back"]["s"] == "5", f"뒤로 = 장면 5 {t['back']}"), (t["intro"]["about"] and t["intro"]["cur"] == 0, f"목록의 소개 링크 = 시작 화면 {t['intro']}"),
        (d["inertia"] == 1 and d["notch"] == 2 and d["key"] == 3 and d["btn"] == 4, f"휠 관성·한 칸·키·포커스한 다음 장면 단추 {d['inertia']},{d['notch']},{d['key']},{d['btn']}"),
        (d["btnHidden"] and d["btnFocus"] and d["cue0"] == 1, f"장면 1~4 꺾쇠 단추 보임·누를 수 있음(44) {d['btnHidden']}·포커스 {d['btnFocus']}, 시작 화면 꺾쇠 누르기 → {d['cue0']}"),
        (d["keyUp"] == d["keys3After"] - 1, f"↑ = 이전 장면 {d['keys3After']}→{d['keyUp']}"),
        (d["home"] == 0 and d["keys3Now"] == 1 and d["keys3After"] == 2, f"Home·키 셋 연타(하나만 줄 세움) {d['home']},{d['keys3Now']}→{d['keys3After']}"),
        (is_list(d["screenClick"]), f"장면 5 액자 누르기 → 목록 {d['screenClick']}"), (not t["errs"] and not d["errs"], f"스크립트 오류 {(t['errs'] + d['errs'])[:2]}")) if not ok]
    check("A-1 소개(WebKit 390 터치·1280 휠/키/단추): 시작 화면(0) → 1 → 5 한 장면씩, 시작 화면 꺾쇠 누르기 = 다음, 장면 1~4에도 꺾쇠 단추가 보이고 누르면·포커스 Enter = 다음, Home = 시작 화면, ↑ = 이전 장면, 연타 = 한 장면(키·단추는 하나 줄 세움), 액자 = 실제 목록, 끝에서 목록 문서(view transition), 목록에서 위로 소개 없음, 뒤로 = 장면 5, 소개 링크",
          not bad, "; ".join(bad[:4]))
    bad = []
    for k, r in out["layout"].items():
        bad += [f"{k} 장면 {s['n']} 넘침 {s['over']}" for s in r["scenes"] if s["over"] > 0]
        bad += [f"{k} 장면 {s['n']} 조작 줄 겹침(그림 {s['figBot']}·글 {s['txtBot']} > {s['ctlTop']})" for s in r["scenes"] if s["overlap"]]
        # 장면 0~4: 보이는 단추 = 꺾쇠(다음 장면) 하나, 누름 영역 44 이상, 하단 가운데(±1px)(12/2 e). 장면 5: 보이는 단추 0(문서의 단추는 늘 하나)
        bad += [f"{k} 장면 {s['n']} 단추 {s['btns']}" for s in r["scenes"] if s["n"] <= 4 and not (len(s["btns"]) == 1 and min(s["btns"][0]["w"], s["btns"][0]["h"]) >= 44 and abs(s["btns"][0]["cx"]) <= 1)]
        bad += [f"{k} 장면 {s['n']} 보이는 단추 {s['btns']}" for s in r["scenes"] if s["n"] == 5 and s["btns"]]
        bad += [f"{k} 장면 {s['n']} 문서의 단추 {s['nbtn']}개" for s in r["scenes"] if s["nbtn"] != 1]
        bad += [f"{k} 끝 상태 ≠ 목록 첫 화면 {r['endDiff']}"] if r["endDiff"]["n"] or not r["endDiff"]["same"] else []
        # 글씨 크기 규칙(2026-12-02): 장면 2~4 제목 한 가지, 장면 1 제목 = 그 1.15배(넓은 화면은 7.1vw 상한 — 1~1.15배), 덧붙임은 장면 1~4 한 가지
        sc = {s["n"]: s for s in r["scenes"]}
        if not (sc[2]["big"] == sc[3]["big"] == sc[4]["big"] and (abs(sc[1]["big"] / sc[2]["big"] - 1.15) < 0.01 or (int(k.split("x")[0]) >= 900 and abs(sc[1]["big"] - int(k.split("x")[0]) * .071) < .5 and 1 <= sc[1]["big"] / sc[2]["big"] <= 1.15)) and sc[1]["sub"] == sc[2]["sub"] == sc[3]["sub"] == sc[4]["sub"]):
            bad.append(f"{k} 글씨 크기 제목 {[sc[n]['big'] for n in (1, 2, 3, 4)]}·덧붙임 {[sc[n]['sub'] for n in (1, 2, 3, 4)]}")
    for w, n in e["nojs"].items():
        steps = [b - a for a, b in zip(n["secs"], n["secs"][1:])]
        if not (n["snap"].startswith("y") and len(n["secs"]) == 6 and all(s >= n["vh"] - 1 for s in steps) and n["over"] <= 0 and "/" in n["links"] and not n["frame"]):
            bad.append(f"스크립트 끔 {w}: {n}")
    bad += [f"움직임 줄임 장면 {n}: {v}" for n, v in e["rm"].items() if not v["still"] or v["cur"] != int(n)]
    bad += [] if is_list(e["rmLeave"]) else [f"움직임 줄임 끝 → 목록 {e['rmLeave']}"]
    check("A-2 소개 배치(WebKit 390×844·390×664·1280×800·2000×1284): 넘침 0, 조작 줄 겹침 0(시작 화면 포함), 글씨 크기 규칙(제목 한 가지 + 장면 1 ×1.15·넓은 화면 7.1vw 상한, 덧붙임 한 가지), 보이는 단추 = 장면 0~4의 꺾쇠 하나(하단 가운데, 누름 영역 44)·장면 5 0(문서에는 단추 하나), 끝 상태 = 목록 첫 화면(픽셀 차이 0), 스크립트 끔 = 시작 화면 + 다섯 장면 세로 문서·스냅·링크, 움직임 줄임 = 멈춘 그림(시작 화면 포함)",
          not bad, "; ".join(bad[:4]) or "; ".join(f"{k} 끝 차이 {r['endDiff']['n']}" for k, r in out["layout"].items()))
    mo = out.get("motion") or {}
    bad = [f"{k}: {m}" for k, r in mo.items() for m in r["bad"]]
    check("A-3 소개 움직임(WebKit 390×844·834×1194·1280×800·2000×1284·3440×1440): 장면 2 더미 끝 튐 ≤ 1px, 조각 안 줄이 상자 가운데(50% ± 4%), 빛의 띠 세로 자리(넓은 화면 50% ± 12%), 다발 → 알림 시간축 40ms마다 덜컹 없음, 시작 화면 로고 → 머리 워드마크 도착 글자 상자 0.5px 안·굵기 같음, 로고 도착 = 마지막 조각 ±60ms, 시작 화면 → 장면 1 로고·조각 겹침 0(40ms마다)·2초 이하, 장면 2 → 3(실제 넘기기) 더미가 한 걸음에 짧은 변 10% 안, 1 ↔ 2 장면 글·조각 겹침 0(40ms마다)",
          bool(mo) and not bad, "; ".join(bad[:4]) or "; ".join(f"{k} 튐 {r['pileJump']}·띠 {r['beamY']}·최대 걸음 {r['bundleWorst']}" for k, r in mo.items()))


def judge_about_ctl(check, ctl):
    """A-4(2026-12-02): 여러 폭·높이(폰 가로·낮은 노트북 창·세로 긴 폰·아이패드 가로/세로 포함 16개)에서 장면 0~5마다
    진행 점·시작 화면 스크롤 안내(장면 5는 끝 안내)와 글·무대 그림(밤길은 사다리꼴 모양, 움직이는 것은 한 주기 전체)의 최소 간격 12px 이상"""
    bad = [f"{k}: {m}" for k, r in (ctl or {}).items() for m in r["worst"]]
    check("A-4 소개 조작 줄 간격(WebKit 27개 크기(아래 safe-area 흉내 9개 포함) × 장면 0~5): 꺾쇠·끝 안내(글자와 단추 상자)와 글·그림(밤길 모양·움직이는 것 경로 포함) 12px 이상",
          bool(ctl) and not bad, "; ".join(bad[:4]) or f"{len(ctl)}개 크기, 가장 가까운 {min(min(v for n, v in r.items() if n != 'worst') for r in ctl.values())}px")


def check_detail_figs(check, site, data, page_url):
    """상세 본문 1단계(2026-12-02): 막대는 값 큰 순서(전후 쌍 = 기준 막대가 있는 묶음은 원래 순서), 영상 구간은 한 쪽에서 한 번만."""
    unsorted, dup = [], []
    for t in data["topics"]:
        f = site / "topic" / t["id"] / "index.html"
        raw = f.read_text(encoding="utf-8")
        for fig in re.findall(r'<figure class="dg (?:dg-bars|fg-rank)">.*?</figure>', raw, re.S):
            vals = [float(m) for m in re.findall(r'fg-rk-v num">[^<\d-]*(-?\d+(?:\.\d+)?)', fig.replace(",", ""))]
            if 'class="fg-rk base' not in fig and 'class="fg-rk em base' not in fig and vals != sorted(vals, reverse=True):
                unsorted.append(f"{page_url(site, f)} {vals}")
        secs = re.findall(r'class="vs-a[^"]*" href="[^"]*&amp;t=(\d+)s"', raw)
        if len(secs) != len(set(secs)):
            dup.append(page_url(site, f))
    check("A9 상세 막대 값 큰 순서(전후 쌍 제외)·영상 구간 쪽마다 한 번(2026-12-02)", not unsorted and not dup, "; ".join((unsorted + dup)[:3]))


def check_head_lines(check, site, data, page_url):
    """'한눈에'를 핵심 수치에 합침(2026-12-02): 공개 쪽에 '한눈에' 블록·라벨 0, glance 줄(값이 head_tiles와 겹치지 않는 것)은 핵심 수치 목록 뒤쪽 줄로 나오고,
    합친 줄은 5개까지, 목록 클래스 n{k}는 줄 수와 같다."""
    bad = []
    for t in data["topics"]:
        f = site / "topic" / t["id"] / "index.html"
        raw = f.read_text(encoding="utf-8")
        if "한눈에" in raw or 'class="glance' in raw:
            bad.append(f"{page_url(site, f)}: 한눈에 블록")
        m = re.search(r'<dl class="figs n(\d+)">(.*?)</dl>', raw, re.S)
        vals = [re.sub(r"<[^>]+>|&nbsp;", " ", v) for v in re.findall(r'<dt class="fig-v num">(.*?)</dt>', m.group(2))] if m else []
        key = lambda v: re.sub(r"\s+", "", v.replace("==", "")).lstrip("~")  # noqa: E731
        tiles = {key(x.get("value", "")) for x in t.get("head_tiles") or []}
        want = []
        for g in t.get("glance") or []:
            if g.get("lead") and g.get("text") and key(g["lead"]) not in tiles and key(g["lead"]) not in want:
                want.append(key(g["lead"]))
        got = [key(v) for v in vals]
        if m and (int(m.group(1)) != len(vals) or len(vals) > 5):
            bad.append(f"{page_url(site, f)}: 핵심 수치 {len(vals)}줄(n{m.group(1)})")
        room = max(0, 5 - len(t.get("head_tiles") or []))
        if [k for k in want[:room] if k not in got]:
            bad.append(f"{page_url(site, f)}: glance 줄이 핵심 수치에 없음 {[k for k in want[:room] if k not in got]}")
    check("A9 '한눈에'는 핵심 수치 뒤쪽 줄로(블록·라벨 0, 겹치는 값 제외, 5줄까지, 2026-12-02)", not bad, "; ".join(bad[:3]))


# 소개 CSS에서 반경 검사를 건너뛰는 그림 요소(누를 것이 아님): 종이 조각·다발(.p>b .p.k>b .fl>b), 잠금 화면·폰 테두리·액자(.lock .ph .frm),
# 알림 카드·아이콘(.nt .nt-i), 빛의 띠 막대(.bar)
LANDING_FIG = r"\.p(?:\.k)?>b|\.fl>b|\.lock\b|\.ph\b|\.frm\b|\.nt\b|\.nt-i\b|\.bar\b"


def check_radius(check, css_files):
    """반경 단계(2026-12-02): 공개·관리·소개 CSS의 border-radius는 토큰(--r-0~3)·0·50%(점)·4px 이하(선·막대 끝·포커스)만. 999px 같은 알약 값과 그 밖의 px 값 금지.
    예외는 스위치(.sw, 관례상 알약)와 슬라이더 손잡이(.trk .hd, 원) 두 곳, 소개(landing.css)는 그림 요소(LANDING_FIG: 종이 조각·다발,
    폰 화면·액자·알림 카드, 빛의 띠 막대)."""
    bad = []
    for f in css_files:
        txt = re.sub(r"/\*.*?\*/", "", f.read_text(encoding="utf-8"), flags=re.S)
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", txt):
            for v in re.findall(r"border-radius\s*:\s*([^;}]+)", body):
                for part in v.replace("!important", "").split():
                    if re.fullmatch(r"var\(--r-[0-3]\)|0|50%|inherit|[0-4](?:\.\d+)?px", part):
                        continue
                    if re.search(r"\.sw\b|\.trk \.hd", sel):
                        continue
                    if f.name == "landing.css" and re.search(LANDING_FIG, sel):
                        continue
                    bad.append(f"{f.name} {sel.strip()[-40:]}: {part}")
    check("A9 반경은 단계 토큰(--r-0~3)·점(50%)·4px 이하만, 단추·칩 알약 0(공개·관리·소개 CSS, 2026-12-02)", not bad, "; ".join(bad[:4]) or f"{len(css_files)}파일")

