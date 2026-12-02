# 소개(/about/) 쪽 빌드. build.py가 render(B)로 부른다(B = build 모듈: esc·write·C·FONT_CSS·SITE_URL).
# 확정 시안 landing/protos/H5 v3(2026-12-01)의 생성기(_work/build.py)에서 확정 판(신문 다발 x · 폰 테두리 bezel · 빛의 띠 beam2 · 화면 풀림 u=1)만 옮겼다.
# 무대의 종이 조각은 시안과 같은 씨앗으로 만든다(같은 배치). 기본 주소 /는 지금처럼 최신 주차 목록이고, 소개는 /about/에만 있다.
# CSS(landing.css)·스크립트(landing.js)는 이 쪽에만 실린다: 목록·상세의 전송량은 그대로.
import hashlib
import html
import random

LOCK_DATE = True  # 잠금 화면 날짜(2026-12-02 사용자: 날짜까지가 낫다): True = "11월 30일 월요일", False = 요일만
LOCK_TIME = "8:00"  # 장면 4 잠금 화면 시각 = 알림이 오는 대략의 시각(주간 발행 월요일 07시 시작). 12/7 실측 뒤 메인이 조정할 수 있다
DESC = "흩어진 기술 소식을 내 기준으로 추린 월요일 아침 한 묶음"  # 서비스 한 줄(build.DEFAULT_DESC와 같은 글)
LIST = "/"  # 이어질 목록 = 최신 주차 목록(기본 주소). 액자 안·끝 장면·머리의 "홈으로"가 모두 이 주소


def f1(v):
    return f"{v:.1f}".rstrip("0").rstrip(".")


def _place(R, n, ok, tries=4000):
    pts = []
    while len(pts) < n and tries:
        tries -= 1
        x, y = R.uniform(*ok["x"]), R.uniform(*ok["y"])
        if "ex" in ok and ok["ex"](x, y):
            continue
        if any(abs(x - a) < ok["dx"] and abs(y - b) < ok["dy"] for a, b in pts):
            continue
        pts.append((x, y))
    return pts


def _bits(R):
    """장면 1의 흩어진 조각 30개(좁은 화면 22개 자리 x·y, 넓은 화면 30개 자리 X·Y). 통과할 것 10개(k), 나머지는 비켜 흐려짐(o).
    통과 순서 = 줄 서는 순서(왼쪽부터). 수는 그림의 밀도일 뿐 화면에 숫자로 나오지 않는다(개수 표현 없음)."""
    mob = _place(R, 22, {"x": (-6, 84), "y": (8.5, 56), "dx": 15, "dy": 6.2})
    wide = _place(R, 30, {"x": (-3, 95), "y": (11, 90), "dx": 9, "dy": 10, "ex": lambda x, y: (x < 60 and y > 30) or (x > 78 and y > 80)})
    # 넓은 화면 장면 1 = 오른쪽 열 안의 자리(열 안 0~100, 12/2 fix-about2). 씨앗을 따로 둬 위의 자리·크기 뽑기 순서는 그대로
    col = _place(random.Random(20261202), 22, {"x": (0, 100), "y": (0, 100), "dx": 17, "dy": 14})
    bits = []
    for i in range(30):
        z = R.choices([1, 2, 3], [3, 4, 3])[0]
        w = R.uniform(70, 104) if z == 1 else R.uniform(56, 80) if z == 2 else R.uniform(40, 58)
        h = w * R.uniform(.6, .72)
        v = R.random() < .2
        x, y = mob[i] if i < len(mob) else (R.uniform(0, 80), R.uniform(10, 50))
        X, Y = wide[i]
        CX, CY = col[i] if i < len(col) else (50, 50)
        fx = (x - 40) * R.uniform(1.4, 2.2)
        fy = (y - 30) * R.uniform(2.0, 3.0) - 10
        bits.append(dict(i=i, z=z, w=w, h=h, v=v, x=x, y=y, X=X, Y=Y, CX=CX, CY=CY, wd=i >= len(mob), r=R.uniform(-24, 24),
                         fx=fx, fy=fy, d=R.uniform(0, .55), t=R.uniform(5.5, 9.5), d2=R.uniform(0, 8),
                         dx=R.uniform(-9, 9), dy=R.uniform(-12, 6), dr=R.uniform(-5, 5)))
    narrow = [b for b in bits if not b["wd"]]
    keep = sorted(sorted(narrow, key=lambda b: (b["z"], -b["w"]))[:10], key=lambda b: b["y"])
    for k, b in enumerate(sorted(keep, key=lambda b: b["x"])):
        b["k"] = k
    for q, b in enumerate(sorted(narrow, key=lambda b: b["x"])):
        b["q"] = q
    for q, b in enumerate(sorted(bits, key=lambda b: (b["wd"], b["CX"]))):  # 넓은 화면 줄 서는 순서 = 열 안 왼쪽부터(넓은 화면 전용 조각은 장면 1에 안 나옴)
        b["Q"] = q
    for j, b in enumerate(b for b in bits if "k" not in b):  # 걸러지는 것: 옆에 얹히거나(셋 중 둘) 밖으로 떨어져 사라진다
        left = j % 2 == 0
        if j % 3 == 2:
            b["x2"], b["X2"] = (-30, 40) if left else (108, 104)
            b["y2"], b["r2"], b["o2"] = R.uniform(140, 260), (-40 if left else 40) + R.uniform(-10, 10), 0
        else:
            b["x2"] = R.uniform(-6, 24) if left else R.uniform(64, 86)
            b["X2"] = R.uniform(46, 60) if left else R.uniform(78, 92)
            b["y2"], b["r2"], b["o2"] = -b["h"] * .78 - R.uniform(0, 10), R.uniform(-14, 14), 1
    return bits


def _bit_html(R, b):
    k = "k" in b
    cls = ["p", f'z{b["z"]}'] + (["v"] if b["v"] else []) + (["wd"] if b["wd"] else []) + (["k"] if k else ["o"])
    st = (f'--x:{f1(b["x"])};--y:{f1(b["y"])};--X:{f1(b["X"])};--Y:{f1(b["Y"])};--CX:{f1(b["CX"])};--CY:{f1(b["CY"])};' + ("" if k else f'--w:{b["w"]:.0f}px;--h:{b["h"]:.0f}px;')
          + f'--r:{b["r"]:.0f}deg;--fx:{b["fx"]:.0f}vw;--fy:{b["fy"]:.0f}vh;--d:{b["d"]:.2f}s;--t:{b["t"]:.1f}s;--d2:-{b["d2"]:.1f}s;'
          f'--dx:{b["dx"]:.0f}px;--dy:{b["dy"]:.0f}px;--dr:{b["dr"]:.0f}deg'
          f';--q:{b.get("q", 0)};--Q:{b["Q"]};--sd:{-1 if b["x"] < 40 else 1};--SD:{-1 if b["CX"] < 50 else 1}')
    if k:  # 통과하는 종이는 장면 내내 64x42 한 상자, 크기는 비율을 지키는 scale로만
        st += (f';--w0:{b["w"]:.0f}px;--h0:{b["h"]:.0f}px;--w:64px;--h:42px;--s1n:{b["w"] / 64:.3f};--s1w:{b["w"] * 1.5 / 64:.3f}'
               f';--col:{b["k"] % 2};--row:{b["k"] // 2};--i:{b["k"]};--j:{R.uniform(-7, 7):.0f}px;--rj:{R.uniform(-4, 4):.0f}deg')
    else:
        st += f';--lv:{b["i"] % 3};--x2:{f1(b["x2"])};--X2:{f1(b["X2"])};--y2:{b["y2"]:.0f}px;--r2:{b["r2"]:.0f}deg;--o2:{b["o2"]}'
    return f'<i class="{" ".join(cls)}" style="{st}"><b></b></i>'


def stage_html():
    """무대(그림만, 글자 없음): 밤길·조각·다발의 끈·빛의 띠·흐르는 조각. 시안과 같은 씨앗 → 같은 배치."""
    R = random.Random(20261201)
    bits = _bits(R)
    order = sorted(bits, key=lambda b: ("k" in b, -b["z"]))  # 먼 조각 먼저(아래), 통과할 것은 맨 위
    bits_html = "".join(_bit_html(R, b) for b in order)
    lamps = "".join(f'<i class="lamp" style="--ls:{s};--ld:-{d}s"></i>' for s, d in [(-1, 0), (1, .4), (-1, .8), (1, 1.2), (-1, 1.6), (1, 2.0)])
    flow = "".join(f'<i class="fl {k}" style="--o:{o};--dl:-{dl}s"><b></b></i>'
                   for k, o, dl in [("ps", "0px", 0), ("bl", "-1", .6), ("br", "1", 1.3), ("ps", "9px", 1.9), ("bl", "-1", 2.6), ("br", "1", 3.1)])
    return (f'<div class="stage" aria-hidden="true">\n<div class="road">{lamps}</div><div class="bits">{bits_html}</div>'
            '<div class="cr fr"><i class="str h"></i><i class="str v"></i><i class="str k"></i></div>\n'
            f'<div class="fx"><i class="beam2"></i></div><div class="flow">{flow}</div>\n<i class="rail"></i><i class="ph"></i>\n</div>\n')


SCENES = [  # (제목, 덧붙임 글, 다음 장면 단서). 2026-12-02 사용자 문구(개수 표현 없음)
    ("매일<br>모으고", "공식 블로그와 커뮤니티,<br> YouTube, GitHub에서.", "다음"),
    ("취향대로<br>고르고", "주제도, 순서도<br> 전부 내 마음대로.", "다음"),
    ("하나로<br>엮어서", "출처를 남기고<br> 관련된 소식은 한데 모읍니다.", "다음"),
    ("문 앞에<br>둡니다", "한 주에 한 번,<br> 알림과 함께.", "다음"),
]
TTL_B = ["매일 곳곳에서<br>모으고", "내 취향대로<br>고르고", "하나로<br>엮어서", "문 앞에<br>가져다 둡니다"]
TTL_D = [  # 두 줄 길이를 맞춘 제목 + 제목과 겹치지 않게 고친 덧붙임(?ttl=d, 12/2)
    ("흩어진 소식을<br>매일 모으고", "공식 블로그와 커뮤니티,<br> YouTube, GitHub에서."),
    ("내 취향대로<br>골라 담고", "주제도, 순서도<br> 전부 내 마음대로."),
    ("관련된 것끼리<br>하나로 엮어", "여러 곳의 글을 한 편으로,<br> 출처는 문장마다."),
    ("매주 한 번<br>문 앞에 둡니다", "준비되면<br> 알림으로 알려 드립니다."),
]  # 제목 길이 비교(?ttl=b, 12/2). 기본은 SCENES의 짧은 제목


WM = '<span>trends</span><i>:</i><b>IT</b>'  # 워드마크 글자(머리·시작 화면의 큰 로고가 같은 글자)

# 시작 화면 큰 로고의 ":" = 톱니 둘(2026-12-02). 톱니는 viewBox 100 안에서 바깥 반지름 50, 몸통(이뿌리) 원 반지름 RC.
# 넘기면 이가 몸통 속으로 들어가고 몸통이 ":" 글자의 점 크기로 줄어 그대로 점이 된다(landing.css v6)
RC = 34


def _gear_path(n, shape):
    """톱니 바깥선(닫힌 다각형). shape: sq 네모난 이(사다리꼴) / sr 네모난 이의 모서리만 둥글림(이 폭 그대로, 2026-12-02 fix-about) / rd 둥근 이 / wv 얕은 물결"""
    import math
    if shape == "sr":  # sq보다 이를 양쪽 0.01씩 넓힌 꼭짓점(깎인 모서리만큼 보이는 폭을 되찾음), 꼭짓점마다 이끝 4.5·이뿌리 3.5(viewBox 단위)만큼 깎아 2차 곡선으로 둥글림
        V, rr = [], []
        for t in range(n):
            for (f, r), c in zip([(.22, RC), (.30, 50), (.70, 50), (.78, RC)], (3.5, 4.5, 4.5, 3.5)):
                a = 2 * math.pi * (t + f) / n
                V.append((50 + r * math.sin(a), 50 - r * math.cos(a)))
                rr.append(c)
        out = []
        for i, (vx, vy) in enumerate(V):
            cut = []
            for qx, qy in (V[i - 1], V[(i + 1) % len(V)]):
                d = math.hypot(qx - vx, qy - vy)
                k = min(rr[i] / d, .5)
                cut.append(f"{vx + (qx - vx) * k:.2f} {vy + (qy - vy) * k:.2f}")
            out.append(f"{'M' if not out else 'L'}{cut[0]}Q{vx:.2f} {vy:.2f} {cut[1]}")
        return "".join(out) + "Z"
    if shape == "sq":  # 이 하나에 꼭짓점 넷: 이뿌리 → 이끝 → 이끝 → 이뿌리
        fr = [(.23, RC), (.31, 50), (.69, 50), (.77, RC)]
    elif shape == "rd":
        fr = [(k / 12, RC + (50 - RC) * max(0.0, math.cos(2 * math.pi * (k / 12 - .5))) ** .7) for k in range(12)]
    else:
        fr = [(k / 8, 46 + 4 * math.cos(2 * math.pi * k / 8)) for k in range(8)]
    pts = []
    for t in range(n):
        for f, r in fr:
            a = 2 * math.pi * (t + f) / n
            pts.append(f"{50 + r * math.sin(a):.1f} {50 - r * math.cos(a):.1f}")
    return "M" + "L".join(pts) + "Z"


def gear_svg(k, n, shape, hole):
    """톱니 하나: 이(.gt) + 몸통 원(.gc) + 가운데 구멍(.gh, 무대 바탕색). 바깥선은 한 번만 쓰고 둘째는 use로. 글자 없음"""
    h = '<circle class="gh" cx="50" cy="50" r="11"/>' if hole else ""
    body = f'<circle class="gc" cx="50" cy="50" r="{RC if shape != "wv" else 44}"/>{h}'
    return (f'<svg class="gr" viewBox="0 0 100 100"><path class="gt" id="gp{k}" d="{_gear_path(n, shape)}"/>{body}</svg>'
            f'<svg class="gr" viewBox="0 0 100 100"><use class="gt" href="#gp{k}"/>{body}</svg>')


GEAR = (8, "sr", True)  # 이 수, 모양, 구멍(2026-12-02 비교에서 네모난 이를 고름 → 같은 날 "전체 테마가 둥글둥글하니 톱니도 조금 동글게"로 모서리만 둥글림. 크기·속도·방향은 landing.css)


def big_logo():
    g = f'<span class="gw">{gear_svg(1, *GEAR)}</span>'
    return f'<span>trends</span><i>:{g}</i><b>IT</b>'


def lock_date(B):
    """잠금 화면 날짜 한 줄: 가장 최근 발행 주의 월요일(액자 안 목록과 같은 주). 발행 시각이 없으면 빌드 날 기준 다음 월요일"""
    import datetime as dt
    w = (getattr(B, "C", None) and B.C.d["weeks"] or [{}])[0]
    try:
        d = dt.date.fromisoformat(w["published_at"][:10])
    except (KeyError, TypeError, ValueError):
        d = dt.date.today() + dt.timedelta(days=(7 - dt.date.today().weekday()) % 7)
    day = f'{"월화수목금토일"[d.weekday()]}요일'
    return f"{d.month}월 {d.day}일 {day}" if LOCK_DATE else day


def body_html(date="12월 7일 월요일"):
    # 장면 0 = 시작 화면(큰 로고). 스크립트가 켜지면 큰 로고(.lg)가 한 번 밀 때 머리 워드마크 자리로 줄어 들어간다
    secs = (f'<section class="sc s0 on" id="s0" aria-labelledby="h0"><div class="in">\n<div class="tx"><h1 class="big lgt" id="h0" tabindex="-1">{WM}</h1></div>\n'
            '<a class="cue" href="#s1">다음</a></div></section>\n')
    for i, (h, sub, cue) in enumerate(SCENES, 1):
        secs += (f'<section class="sc s{i}" id="s{i}" aria-labelledby="h{i}"><div class="in">\n'
                 f'<div class="tx"><h2 class="big" id="h{i}" tabindex="-1" data-b="{html.escape(TTL_B[i - 1])}" data-d="{html.escape(TTL_D[i - 1][0])}">{h}</h2>\n<p class="sub" data-d="{html.escape(TTL_D[i - 1][1])}">{sub}</p></div>\n'
                 f'<a class="cue" href="#s{i + 1}">{cue}</a></div></section>\n')
    secs += ('<section class="sc s5" id="s5" aria-labelledby="h5"><div class="in">\n'
             f'<div class="tx"><h2 class="big" id="h5" tabindex="-1">이번 주<br>브리핑</h2>\n<a class="go" href="{LIST}">홈으로</a></div></div></section>\n')
    return (f'<header class="hd"><a class="wm" href="#s0" aria-label="trends:IT 소개 처음으로">{WM}</a>'
            f'<a class="skip" href="{LIST}">홈으로</a></header>\n<div class="sky" aria-hidden="true"><i class="glow"></i></div>\n'
            + stage_html()
            + f'<div class="lg" aria-hidden="true">{big_logo()}</div>\n'
            + '<div class="screen" aria-hidden="true"><div class="scr-in"><iframe tabindex="-1" loading="eager"></iframe></div><i class="frm"></i>\n'
            f'<div class="lock"><p class="lk-d">{date}</p><p class="lk-t">{LOCK_TIME}</p><div class="nt"><span class="nt-i"><b>t:</b><i class="dot"></i></span>'
            '<span class="nt-t"><b>trends:IT</b><span>이번 주 브리핑이 도착했습니다</span></span></div></div></div>\n'
            f'<main class="doc">\n{secs}</main>\n'
            '<nav class="ctl" aria-label="소개 장면">'
            '<button class="nx" type="button"><span class="vh">다음 장면</span><span class="chv" aria-hidden="true"><i></i><i></i><i></i></span></button></nav>\n'
            f'<a class="go5" href="{LIST}">지금 바로 열어 보세요</a>\n<p class="vh" id="live" aria-live="polite"></p>\n')


def render(B):
    """/about/index.html + assets/landing.<해시>.css. 글꼴은 목록과 같은 core·rest 조각(소개 문구의 글자는 core에 들어 있다)."""
    css = B.FONT_CSS + (B.SRC / "landing.css").read_text(encoding="utf-8")
    name = f"landing.{hashlib.sha256(css.encode()).hexdigest()[:10]}.css"
    B.write(f"assets/{name}", css)
    script = (B.SRC / "landing.js").read_text(encoding="utf-8")
    esc, title = B.esc, "소개 - trends:IT"
    head = ('<!doctype html>\n<html lang="ko" class="a" data-v="x" data-f="bezel" data-r="beam2" data-u="1"><head><meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n'
            f"<title>{esc(title)}</title>\n"
            '<link rel="icon" href="/favicon.ico" sizes="any"><link rel="icon" href="/favicon.svg" type="image/svg+xml">\n'
            '<link rel="apple-touch-icon" href="/apple-touch-icon.png"><meta name="theme-color" content="#1f2119">\n'
            '<link rel="manifest" href="/manifest.webmanifest">\n'  # 홈 화면에 더해도 start_url = /(목록)
            f'<meta name="description" content="{esc(DESC)}">\n'
            '<meta property="og:type" content="website"><meta property="og:site_name" content="trends:IT">\n'
            f'<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(DESC)}">\n'
            f'<meta property="og:url" content="{B.SITE_URL}/about/"><meta property="og:image" content="{B.SITE_URL}/og-image.png">\n'
            '<meta name="twitter:card" content="summary_large_image">\n'
            f'<link rel="stylesheet" href="/assets/{name}">\n'
            + "".join(f'<link rel="preload" href="/assets/fonts/Pretendard-{w}.core.woff2" as="font" type="font/woff2" crossorigin>\n' for w in ("Medium", "Regular"))
            + "</head>")
    B.write("about/index.html", f"{head}\n<body>\n{body_html(lock_date(B))}<script>{script}</script>\n</body></html>\n")
