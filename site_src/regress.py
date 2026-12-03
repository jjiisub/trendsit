"""회귀 목록의 "되돌리면 잡는가" 시험(2026-12-01, docs/reference/s6_design/REGRESSIONS.md).

항목마다 고친 자리를 일부러 되돌린 site_src 사본으로 사이트를 빌드하고, 그 항목을 지키는 검사만(gate.js GATE_ONLY) 돌려
그 검사가 실패하는지 본다. 되돌리지 않은 사본에서는 같은 검사가 통과해야 한다(--base). 실행 폴더·저장소 파일은 바꾸지 않는다.

사용: uv run python site_src/regress.py --data <site.json> [--only R03,R07] [--base]
무겁다(항목마다 빌드 + 브라우저). 02:00 nightly 전후에는 돌리지 않는다. 열 때 아래 띠(P-4)는 GATE_QUICK으로 WebKit 390×844만 돈다(전체는 check.py).
"""

import argparse
import functools
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading

SRC = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import check  # noqa: E402
import check_public as cp  # noqa: E402

HOME = {"name": "home", "path": "/"}

# 항목: (id, 이름, [(파일, 고친 글, 되돌린 글)], GATE_ONLY, 판정할 검사 이름 앞부분, 추가 페이지)
ITEMS = [
    ("R01", "타일 글자 넘침", [("build.py", "if len(t) <= 16:", "if len(t) <= 32:")], "gates", ("A8", "A9"), ["/topic/w40-llamaindex-context/"]),
    ("R02", "열 때 확 뜸(첫 장면 없이 완성)", [("paper.js", "pose(0); await frame(); await pose(1, 520, false, LIFT);", "await pose(1, 520, false, LIFT);")], "band", ("P-4",), []),
    ("R03", "열 때 아래 투명(올라오는 층 fixed)", [("trendsit.css", ".ov.fly{position:absolute;", ".ov.fly{position:fixed;top:0;")], "band", ("P-4",), []),
    ("R04", "닫은 뒤 스크롤 위치", [("paper.js", "TC.content = tc0; scrollTo(0, y);", "TC.content = tc0;")], "paper", ("P-1",), []),
    ("R05", "아래 막대 색(폰: 화면 아래에 고정 요소)", [("paper.js", "rest = r && !WIDE.matches;", "rest = false;")], "paper", ("P-1",), []),
    ("R06", "넓은 화면 배경이 종이와 함께 스크롤", [("paper.js", 'Object.assign(L.style, { position: "fixed",', 'Object.assign(L.style, { position: WIDE.matches ? "absolute" : "fixed",')], "paper", ("P-1",), []),
    ("R07", "폰 배경이 같이 올라감", [("paper.js", 'Object.assign(L.style, { position: "fixed",', 'Object.assign(L.style, { position: WIDE.matches ? "fixed" : "absolute",')], "paper", ("P-1",), []),
    ("R08a", "인용 배지 크기(옛 44 상자 안 28 칸)", [("trendsit.css", "font-size:max(10.5px,.66em);line-height:1.05;", "font-size:12.5px;line-height:1;min-height:28px;display:inline-flex;align-items:center;justify-content:center;")], "cite", ("P-3",), []),
    ("R08b", "붙은 번호 오탭(영역 나누기 없음)", [("trendsit.css", ".cite:has(+.cite)>.ref::after{left:auto;right:-1.5px;margin-left:0}", ""), ("trendsit.css", ".cite+.cite>.ref::after{left:-1.5px;margin-left:0}", "")], "cite", ("P-3",), []),
    ("R09", "PC 72px 튐", [("paper.js", 'e.style.top = "0px"; const n = top(e)', 'e.style.top = ""; const n = top(e)')], "paper", ("P-1",), []),
    ("R10", "시트 다시 열기 움직임 없음", [("paper.js", 'WK.style.transform = WK.style.transition = "";', 'css(WK, 0, { transform: "" });')], "paper", ("P-1",), []),
    ("R11", "색인 탭 튐·기록 쌓임", [("paper.js", 'if (a.classList.contains("tab")) {', 'if (false) {')], "behavior", ("A10",), []),
    ("R12", "소개 더미 끝 튐", [("landing.css", ".p.k{--u:calc(var(--ks) / var(--kb));--pkx:calc(var(--gx) - 32px + var(--u) * var(--j) * .5);--pky:calc(var(--py) - 21px + var(--u) * (14px - var(--i) * 3px))}", "")], "aboutmotion", ("A-3",), []),
    ("R13", "소개 조각 안 표시 가운데(넓은 화면)", [("landing.css", ".p{--hh:calc(var(--h) * var(--m))}", ".p{--hh:var(--h)}")], "aboutmotion", ("A-3",), []),
    ("R14", "소개 장면 2 세로 자리(PC, 모의 회귀: 고정 px)", [("landing.css", '[data-r="beam2"]{--L:calc(50svh - 6px);', '[data-r="beam2"]{--L:330px;')], "aboutmotion", ("A-3",), []),
    ("R15", "다발 → 알림 덜컹(모의 회귀: 다발이 알림으로 작아지는 전환을 즉시)", [("landing.css", "--td:.62s;--tl:calc(var(--i) * .028s);", "--td:0s;--tl:0s;")], "aboutmotion", ("A-3",), []),
    ("R16", "닫을 때 아래 막대 띠(닫는 동안 뒤 목록·어둠막 fixed)", [("paper.js", "    if (p < 1) loose(true);", "    if (false) loose(true);")], "close", ("P-5",), []),
    ("R16b", "닫힐 때 종이가 화면 아래에 남았다 덜컥 사라짐(내려가는 거리 = innerHeight + 읽던 자리, 큰 뷰포트·여유 없음)", [("paper.js", "far = Math.max(innerHeight, big) + 48 + scrollY", "far = innerHeight + scrollY")], "close", ("P-5",), []),
    ("R16c", "닫힐 때 끝에서 느려져 화면 아래에 머묾(감속 곡선)", [("paper.js", "false, DROP);", "false, EZ);")], "close", ("P-5",), []),
    ("R17", "같은 근거 번호를 다시 눌러도 안 칠해짐(다시 칠하기 뺌)", [("paper.js", 'if (x && x.matches(":target")) {', "if (false) {")], "srcflash", ("P-6",), []),
    ("R17c", "같은 근거 번호를 다시 누르면 출처로 안 감(WebKit 띄운 종이)", [("paper.js", "e.preventDefault(); x.scrollIntoView(); ", "")], "srcflash", ("P-6",), []),
    ("R17b", "도착한 출처가 칠한 채 그대로(움직임 뺌)", [("trendsit.css", "animation:src-hl 1.8s var(--ease-p)", "animation:none")], "srcflash", ("P-6",), []),
    ("R18", "'한눈에' 줄이 핵심 수치에 안 붙음(모의 회귀: glance 줄 버림)", [("build_figs.py", "    return out[:5]", "    return tile_order(t)")], "static", ("A9 '한눈에'",), []),
    ("R19", "단추가 판보다 둥긂(모의 회귀: 단추 알약)", [("../trendsit/admin/ui/admin.css", "padding:0 18px;border:0;border-radius:var(--r-1);cursor:pointer;", "padding:0 18px;border:0;border-radius:999px;cursor:pointer;")], "static", ("A9 반경",), []),
    ("R20", "시작 화면 로고가 머리 워드마크 자리와 다른 크기로 도착(모의 회귀: 잰 글꼴 크기 대신 고정)", [("landing.css", "font-size:var(--wmF,19px);opacity:0", "font-size:15px;opacity:0")], "aboutmotion", ("A-3",), []),
    ("R21", "진행 점이 밤길 모서리에 걸침(넓은 화면, 길 아래 끝을 옛 8svh로)", [("landing.css", "top:14svh;bottom:calc(100svh - var(--sb))}", "top:14svh;bottom:8svh}")], "aboutctl", ("A-4",), []),
    ("R23", "시작 화면 → 장면 1에서 흩어지는 조각이 움직이는 로고를 덮음(출발 지연 고르기를 뺌)", [("landing.js", "let dl = d0[i]; while (dl < 1200 && hit(a[i], z[i], dl, td, T)) dl += 20; return dl;", "return d0[i];")], "aboutmotion", ("A-3",), []),
    ("R24", "장면 2 → 3에서 더미가 전환 없이 다발 자리로 순간 이동(넘기기 안에서 방향을 먼저 바꾸고 스타일을 읽음)", [("landing.js", "    R.dataset.dir = back ? 'b' : 'f'; R.dataset.from = cur;\n    if (!back", "    if (!back"), ("landing.js", "    // 시작 화면의 톱니: 떠날 때", "    R.dataset.dir = back ? 'b' : 'f'; R.dataset.from = cur;\n    // 시작 화면의 톱니: 떠날 때")], "aboutmotion", ("A-3",), []),
    ("R25", "PC 짧은 글: 올라오는 층에서만 종이가 화면 아래까지 늘었다 줄어듦(층 안 최소 높이 되살림)", [("trendsit.css", ".sh-in,.ov.fly .sh-in{min-height:0;", ".sh-in{min-height:0;")], "paper", ("P-2",), []),
    ("R26", "폰 맨 위 고무줄 자리에 밝은 띠(앉은 동안 배경을 위 틈만)", [("paper.js", 'const OS = "30lvh";', 'const OS = "0px";')], "paper", ("P-1",), []),
    ("R27", "관리 링크가 일반 브라우저에도 보임(기본 숨김 뺌)", [("trendsit.css", ".to-adm{display:none}\n", "")], "paper", ("P-2",), []),
    ("R32", "시작 화면 → 장면 1: 로고가 마지막 조각보다 늦게 도착(조각 길이를 로고에 맞추지 않음)", [("landing.js", "const td = Math.min(1300, Math.max(700, T - Math.max(...D)));", "const td = 800;")], "aboutmotion", ("A-3",), []),
    ("R33", "시작 화면 로고가 워드마크와 0.8px 어긋난 자리에 도착해 바꿔 낄 때 덜컥(모의 회귀)", [("landing.js", "lgdx: wq.left + wq.width / 2 - lg.offsetWidth / 2,", "lgdx: wq.left + wq.width / 2 - lg.offsetWidth / 2 + .8,")], "aboutmotion", ("A-3",), []),
    ("R35", "아주 넓은 화면에서 글은 왼쪽 끝·그림은 오른쪽으로 벌어짐(가운데 1600 상한을 뺌)", [("landing.css", ":root{--v:min(1vw,16px);--o:max(0px,calc(50vw - 800px))}", ":root{--v:1vw;--o:0px}")], "aboutmotion", ("A-3",), []),
    ("R36", "좁은 화면 1 → 2에서 올라오는 장면 2 글('내 기준으로')이 아직 위쪽에 있는 조각과 겹침(글을 조각이 비운 뒤로 미룸을 뺌)", [("landing.css", ".s2.on .tx{transition:opacity .5s var(--ease) .88s,translate .7s var(--ease) .84s}", ".s2.on .tx{transition:opacity .5s var(--ease) .34s,translate .7s var(--ease) .3s}")], "aboutmotion", ("A-3",), []),
    ("R37", "넓은 화면 장면 1 조각이 글 열로 들어옴(오른쪽 열 자리 식을 왼쪽으로)", [("landing.css", "--PC:calc(var(--o) + (51 + var(--CX) * .42) * var(--v))", "--PC:calc(var(--o) + (11 + var(--CX) * .42) * var(--v))")], "aboutmotion", ("A-3",), []),
    ("R22", "장면 1~4에 꺾쇠(다음 장면)가 안 보임(12/2 e 이전 규칙: 시작 화면에만)", [("landing.css", '.js[data-n="5"] .nx:not(:focus-visible){opacity:0;clip-path:inset(50%);pointer-events:none;transition:opacity .6s ease,clip-path 0s .6s}', '.js:not([data-n="0"]) .nx:not(:focus-visible){opacity:0;clip-path:inset(50%);pointer-events:none;transition:opacity .6s ease,clip-path 0s .6s}')], "about", ("A-1", "A-2"), []),
    ("R38", "장면 1~4 꺾쇠가 밤길·폰 아래 끝에 붙음(무대 아래 한계를 옛 점 줄 기준으로)", [("landing.css", ":root{--sb:calc(var(--ct) - 28px)}", ":root{--sb:calc(var(--ct) - 16px)}"), ("landing.js", "const ctlTop = () => $('.ctl').offsetTop - 16;", "const ctlTop = () => $('.ctl').offsetTop;")], "aboutctl", ("A-4",), []),
    ("R39", "장면 5 끝 안내 글이 폰 테두리 아래 끝에 걸침(아래 safe-area가 있는 아이폰, 틀 아래 끝을 고정값 --fb로만)", [("landing.js", "fh: Math.min(H - m - b, gt - 21 - m)", "fh: H - m - b")], "aboutctl", ("A-4",), []),
    ("R40", "폰 가로(아래 safe-area 21px) 시작 화면 더미가 스크롤 안내 꺾쇠에 닿음(더미 자리·크기 맞춤을 뺌)", [("landing.css", "@media (max-width:899px) and (max-height:459px){:root{--pz:1.2;--py0:calc((42svh + var(--LG) / 2 + var(--ct) - 12px) / 2)}}", "")], "aboutctl", ("A-4",), []),
]


def judge(out, only, data):
    res = []
    collect = lambda name, ok, detail="": res.append((name, bool(ok), detail))  # noqa: E731
    check.check, cp_check = collect, collect
    if only == "gates":
        for e in out["gates"]:
            miss = check.gate9(e["gate"], 812) + ([f'{e["vw"]} 타일 글자 잘림 {e["gate"]["tileOverflowBad"]}'] if e["gate"]["tileOverflowBad"] else [])
            collect(f'{"A8" if e["browser"] == "chromium" else "A9"} {e["vw"]} {e["page"]}', not miss, "; ".join(miss))
    if only == "paper":
        cp.judge_paper(cp_check, out["paper"])
    if only == "cite":
        cp.judge_cite(cp_check, out["paper"])
    if only == "band":
        cp.judge_band(cp_check, out["paper"].get("band"))
    if only == "behavior":
        b = out["behavior"]
        collect("A10 Chromium 탭", b["tabScroll"]["keep"]["y"] == 60 and b["tabScroll"]["keep"]["grew"] == 0, str(b["tabScroll"]["keep"]))
        check._check_mobile_tab_scroll(out["tabScrollMobile"])
    if only == "close":
        cp.judge_close(cp_check, out["paper"].get("close"))
    if only == "srcflash":
        cp.judge_srcflash(cp_check, out["paper"].get("srcFlash"))
    if only == "aboutctl":
        cp.judge_about_ctl(cp_check, out["about"].get("ctl"))
    if only == "about":
        cp.judge_about(cp_check, out["about"])
    if only == "aboutmotion":
        mo = out["about"]["motion"]
        bad = [f"{k}: {m}" for k, r in mo.items() for m in r["bad"]]
        collect("A-3 소개 움직임", not bad, "; ".join(bad[:3]))
    return res


def run_item(item, data_path, base_only):
    iid, name, patches, only, prefixes, extra = item
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=f"regress-{iid}-"))
    try:
        src = tmp / "site_src"
        shutil.copytree(SRC, src, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(SRC.parent / "trendsit" / "admin" / "ui", tmp / "trendsit" / "admin" / "ui")   # 관리 화면 CSS(반경 검사용 사본)
        applied = True
        if not base_only:
            for f, old, new in patches:
                p = src / f
                t = p.read_text(encoding="utf-8")
                if old not in t:
                    applied = False
                    break
                p.write_text(t.replace(old, new, 1), encoding="utf-8")
        if not applied:
            return iid, name, "되돌림 자리 없음(코드가 바뀜)", []
        site = tmp / "site"
        r = subprocess.run([sys.executable, str(src / "build.py"), "--data", str(data_path), "--out", str(site)], capture_output=True, text=True)
        if r.returncode:
            return iid, name, f"빌드 실패 {r.stderr[-200:]}", []
        if only == "static":
            data = json.loads(pathlib.Path(data_path).read_text(encoding="utf-8"))
            res = []
            collect = lambda n, ok, d="": res.append((n, bool(ok), d))  # noqa: E731
            cp.check_head_lines(collect, site, data, check.page_url)
            cp.check_radius(collect, [src / "trendsit.css", src / "tokens.css", src / "landing.css", tmp / "trendsit" / "admin" / "ui" / "admin.css"])
            res = [x for x in res if x[0].startswith(prefixes)]
            return iid, name, "잡음" if any(not ok for _, ok, _ in res) else "놓침", res
        node, pw = check.find_playwright()
        handler = type("Q", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *a: None})
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(handler, directory=str(site)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        data = json.loads(pathlib.Path(data_path).read_text(encoding="utf-8"))
        topic = next(t for t in data["topics"] if len(t["sources"]) >= 3)
        pages = [HOME] + [{"name": f"topic {p}", "path": p, "topic": True} for p in extra] + [{"name": f'topic {topic["id"]}', "path": f'/topic/{topic["id"]}/', "topic": True, "longTopic": True}]
        try:
            g = subprocess.run([node, str(src / "gate.js"), pw, f"http://127.0.0.1:{server.server_address[1]}", json.dumps(pages), str(src / "tokens.css")],
                               capture_output=True, text=True, timeout=1800, env={**os.environ, "GATE_ONLY": only, "GATE_QUICK": "1"})
        finally:
            server.shutdown()
        if g.returncode:
            return iid, name, f"gate.js 실패 {g.stderr[-300:]}", []
        res = [x for x in judge(json.loads(g.stdout), only, data) if x[0].startswith(prefixes)]
        return iid, name, "잡음" if any(not ok for _, ok, _ in res) else "놓침", res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--base", action="store_true", help="되돌리지 않은 사본으로(같은 검사가 통과해야 함)")
    a = ap.parse_args()
    want = set(filter(None, a.only.split(",")))
    for item in ITEMS:
        if want and item[0] not in want:
            continue
        iid, name, verdict, res = run_item(item, a.data, a.base)
        if a.base:
            verdict = "통과" if res and all(ok for _, ok, _ in res) else f"기준 실패({verdict})"
        fails = [f"{n}: {d}" for n, ok, d in res if not ok]
        print(json.dumps({"id": iid, "name": name, "verdict": verdict, "fail": fails[:2]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
