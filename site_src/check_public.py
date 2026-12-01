# TrendsIT 사이트 검증 중 공개 화면 쪽(2026-12-01 종이 디자인 이식에서 check.py를 나눔: check.py 줄 수 상한 480).
# check.py가 불러 쓴다. 판정 결과는 check.py의 check()로 기록한다(같은 PASS/FAIL 줄).
#  - C-4 스크립트 규칙(새): 공개 쪽은 빌드가 넣은 인라인 스크립트(paper.js) 하나만, src 있는 script 0, 다른 출처로 가는 요청 문자열 0, 관리 화면은 script 0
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


def check_scripts(check, site, pages, script_src, page_url):
    """C-4(2026-12-01 개정, 'script 0' → 허용 조건): 공개 쪽 script는 인라인 하나(내용 = paper.js, 해시 비교)이고 주차 목록·상세에만.
    src 있는 script 0, 관리 화면 script 0, 스크립트 글에 다른 출처 주소·eval·다른 요청 통로 0, fetch는 url() 한 곳뿐."""
    want = hashlib.sha256(script_src.encode()).hexdigest()
    bad = []
    for f, p in pages.items():
        u = page_url(site, f)
        if any(src for src, _ in p.scripts):
            bad.append(f"{u} src 있는 script")
        if is_admin(site, f):
            bad += [f"{u} 관리 화면 script {len(p.scripts)}"] if p.scripts else []
            continue
        paper = re.fullmatch(r"index\.html|(?:week|topic)/[^/]+/index\.html", f.relative_to(site).as_posix())
        if len(p.scripts) != (1 if paper else 0):
            bad.append(f"{u} script {len(p.scripts)}개(주차 목록·상세는 1, 나머지 0)")
        bad += [f"{u} 인라인 script가 paper.js와 다름" for _, text in p.scripts if hashlib.sha256(text.encode()).hexdigest() != want]
    hits = SCRIPT_BANNED.findall(script_src)
    fetches = re.findall(r"\bfetch\((.*?)\)\.then", script_src)
    check("C-4 공개 쪽 script = 빌드가 넣은 인라인 paper.js 하나(해시 일치, 주차 목록·상세만), src 있는 script 0, 관리 화면 script 0",
          not bad, "; ".join(bad[:3]) or f"sha256 {want[:12]}")
    check("C-4 스크립트 글: 다른 출처 주소·eval·XHR·beacon·소켓·워커 0, fetch는 같은 출처 상세 주소(url(s)) 한 곳",
          not hits and fetches == ["url(s)"], f"금지 {hits[:3]} fetch {fetches}")


def check_public_links(check, site, pages, page_url):
    """공개 화면(주차 목록·상세·전체 주차·404)에서 관리 화면으로 가는 링크 0(2026-12-01: 소스·키워드·실행 기록은 관리 영역으로)."""
    bad = [f"{page_url(site, f)} → {h}" for f, p in pages.items() if not is_admin(site, f)
           for _tag, _rel, k, h in p.links if k == "href" and re.match(r"/(runs|sources|keywords)/", h)]
    check("공개 화면에서 소스·키워드·실행 기록 링크 0(쪽은 그대로 생성)", not bad, "; ".join(bad[:3]))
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
                 if n is None or not 1 <= int(n) <= 4 or int(n) != cnt]
    check("A9 핵심 수치(.figs) 자식 수 1~4와 n{k} 클래스 일치", not bad_tiles, "; ".join(bad_tiles[:3]))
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
        if w != "390":  # 넓은 화면: 종이 스크롤 0·600·끝에서 종이 바깥 세 점이 어둠막이고 얼린 목록이 화면을 다 덮음
            bad += [f"{w}: 종이 스크롤 {b['y']}에서 바깥 배경이 빠짐 {b}" for b in r.get("bg") or [{"y": None}] if not (all(b.get("scrim") or [False]) and b.get("listCovers"))]
        if w == "1280":
            bad += [f"1280: {m}" for ok, m in ((want(r["outside"], home), "바깥 누르기로 안 닫힘"), (want(r["xClose"], home), "×로 안 닫힘")) if not ok]
        else:
            bad += [f"{w}: {m}" for ok, m in ((r["gripTap"]["ov"], "손잡이 탭으로 닫힘"), (want(r["gripBack"], home), "손잡이 뒤 뒤로")) if not ok]
    check("P-1 종이(WebKit 390·834·1280): 열기·뒤로·손으로 닫기 scrollY 불변, 다음 2번 뒤 뒤로 한 번 = 목록, 바깥·×/손잡이, 앞으로·새로고침, 시트, 넓은 화면 배경 유지(스크롤 0·600·끝), 바로 연 상세, 넘침 0, 오류 0",
          not bad, "; ".join(bad[:4]) or "; ".join(f"{w} 닫기 {r['before']['y']}→{r['closed2']['y']}" for w, r in out["flows"].items()))
    e = out["edge"]
    bad = [m for ok, m in ((e["slowEarly"]["sk"] and e["slowEarly"]["title"] == e["slowRow"], f"느린 망: 빈 종이 {e['slowEarly']}"), (not e["slowLate"]["sk"] and e["slowLate"]["ov"], "느린 망: 채워지지 않음"),
                           (e["fail"]["want"].endswith(e["fail"]["path"]) and e["fail"]["paper"], f"가져오기 실패 → 이동 {e['fail']}"),
                           (e["rmOpen"]["ov"] and e["rmBack"]["y"] == e["rmBefore"] and not e["rmBack"]["ov"], f"움직임 줄임 {e['rmBack']}"),
                           (e["nojs"]["path"] == e["nojs"]["want"] and e["nojs"]["paper"] and e["nojs"]["rowsAllLinks"] and e["nojs"]["sheet"], f"스크립트 끔 {e['nojs']}")) if not ok]
    check("P-2 종이 가장자리(WebKit 390): 느린 망 빈 종이 → 채움, 가져오기 실패 → 그 문서로 이동, 움직임 줄임 scrollY 불변, 스크립트 끔 = 행 링크·시트 popover",
          not bad, "; ".join(bad))
