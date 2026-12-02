# 파비콘·앱 아이콘 SVG 원본(2026-12-02, 종이·올리브 테마). 실행: python3 site_src/icons_src/make_icons.py [--all 비교폴더]
# 기본: 고른 안(PICK)의 SVG를 site_src/static/에 쓴다(--og: 공유 이미지 톱니만)(favicon.svg·favicon-16.svg·apple-touch-icon.svg, 192·512용 icon-maskable.svg는 이 폴더).
# PNG·ICO·og-image는 render.js가 이 SVG에서 만든다(node render.js <playwright-core>). 의존성 없음: 글자 모양은 Pretendard 500의 "t"·":" 윤곽을 그대로 옮겨 둠.
# 공유 이미지의 ":" 톱니(og-gear.svg·og-gear2.svg, 이 폴더)도 여기서 쓴다: 소개 시작 화면 큰 로고와 같은 톱니(build_landing의 _gear_path·RC·구멍 11).
import math
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
STATIC = HERE.parent / "static"
PAPER, BOARD, LIFT, FLOOR, INK, OLIVE, NIGHT, OLI_L = "#f4f0e6", "#f4f0e6", "#fbf9f3", "#e7e1d4", "#24211c", "#4d5c2c", "#1f2119", "#b8c38c"
# Pretendard Medium(upm 2048) 윤곽. t: x 44~654, ":": x 128~412, 둘 다 y -14~(1346 | 1060), 위가 +
T = ("M638 916H416V320Q416 237 450.5 206.5Q485 176 546 174Q574 174 634 178Q640 180 654 180V-6Q594 -14 520 -14Q433 -14 361 18Q289 50 246 115.5"
     "Q203 181 204 276V916H44V1086H204V1346H416V1086H638Z")
COLON = [(270, 128), (270, 918)]  # 두 점의 가운데(지름 284)
DOT_R = 142


def glyph_t(x, base, s, fill):
    """글자 t를 (x = 왼쪽 끝, base = 기준선 y, s = 배율)에 놓는다(SVG는 아래가 +라 y를 뒤집음)"""
    return f'<path fill="{fill}" transform="translate({x - 44 * s:.2f} {base:.2f}) scale({s:.5f} {-s:.5f})" d="{T}"/>'


def colon(x, base, s, fill, r=DOT_R):
    """":"의 두 점. x = 점 왼쪽 끝"""
    return "".join(f'<circle fill="{fill}" cx="{x + r * s:.2f}" cy="{base - cy * s:.2f}" r="{r * s:.2f}"/>' for _cx, cy in COLON)


def t_colon(cx, base, h, tf, cf, gap=60):
    """"t:"를 가운데 cx에, 글자 높이(t의 위 끝 ~ 기준선) h로"""
    s, r = h / 1346, DOT_R * 1.2  # 아이콘에서는 ":" 점을 1.2배(작은 크기에서 t에 묻히지 않게)
    w = (654 - 44 + gap + 2 * r) * s
    x0 = cx - w / 2
    return glyph_t(x0, base, s, tf) + colon(x0 + (654 - 44 + gap) * s, base, s, cf, r)


def gear(cx, cy, r, fill, hole=None, n=8):
    rc = r * .68
    pts = []
    for t in range(n):
        for f, rr in ((.23, rc), (.31, r), (.69, r), (.77, rc)):
            a = 2 * math.pi * (t + f) / n
            pts.append(f"{cx + rr * math.sin(a):.2f} {cy - rr * math.cos(a):.2f}")
    h = f'<circle fill="{hole}" cx="{cx}" cy="{cy}" r="{r * .22:.2f}"/>' if hole else ""
    return f'<path fill="{fill}" d="M{"L".join(pts)}Z"/><circle fill="{fill}" cx="{cx}" cy="{cy}" r="{rc:.2f}"/>{h}'


def svg(body, size=64, extra=""):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}">{extra}{body}</svg>'


def tile(fill, rx=14, stroke=None):
    st = f' stroke="{stroke}" stroke-width="1"' if stroke else ""
    return f'<rect x=".5" y=".5" width="63" height="63" rx="{rx}" fill="{fill}"{st}/>'


# 후보: (이름, 64 그림 함수(full = 가장자리까지 채운 앱 아이콘이면 True))
def a_olive(full=False):   # 올리브 타일 + 종이색 t + 밝은 올리브 ":" = 소개 장면 4 알림 아이콘과 같은 것
    return (f'<rect width="64" height="64" fill="{OLIVE}"/>' if full else tile(OLIVE)) + t_colon(32, 46, 30, "#f6f3e9", "#cfd7a6")


def b_paper(full=False):   # 종이 타일 + 먹색 t + 올리브 ":"
    return (f'<rect width="64" height="64" fill="{PAPER}"/>' if full else tile(PAPER, stroke="#cfc6b3")) + t_colon(32, 46, 30, INK, OLIVE)


def c_colon(full=False):   # ":" 두 점만
    return (f'<rect width="64" height="64" fill="{PAPER}"/>' if full else tile(PAPER, stroke="#cfc6b3")) + "".join(
        f'<circle fill="{OLIVE}" cx="32" cy="{y}" r="8.5"/>' for y in (20, 44))


def d_gears(full=False):   # 톱니 둘(시작 화면 로고의 ":"와 같은 모양)
    bg = PAPER
    return (f'<rect width="64" height="64" fill="{bg}"/>' if full else tile(bg, stroke="#cfc6b3")) + gear(32, 19.5, 12, OLIVE, bg) + gear(32, 44.5, 12, OLIVE, bg)


def e_night(full=False):   # 밤 바탕 + 종이색 t + 밝은 올리브 ":"
    return (f'<rect width="64" height="64" fill="{NIGHT}"/>' if full else tile(NIGHT)) + t_colon(32, 46, 30, "#eee8da", OLI_L)


def f_pile(full=False):    # 종이 한 더미 위의 ":"
    bg = FLOOR
    return ((f'<rect width="64" height="64" fill="{bg}"/>' if full else tile(bg, stroke="#cfc6b3"))
            + '<rect x="13" y="17" width="38" height="32" rx="3" fill="#bfb69f" transform="rotate(-8 32 33)"/>'
            + '<rect x="13" y="16" width="38" height="32" rx="3" fill="#d9d1bd" transform="rotate(5 32 32)"/>'
            + f'<rect x="13" y="15" width="38" height="32" rx="3" fill="{LIFT}"/>'
            + "".join(f'<circle fill="{OLIVE}" cx="32" cy="{y}" r="4.6"/>' for y in (24.5, 37.5)))


def g_fold(full=False):    # 접힌 모서리 종이 + 두 점
    bg = OLIVE
    return ((f'<rect width="64" height="64" fill="{bg}"/>' if full else tile(bg))
            + f'<path fill="{LIFT}" d="M15 10H39L49 20V54H15Z"/><path fill="#d9d1bd" d="M39 10V20H49Z"/>'
            + "".join(f'<circle fill="{OLIVE}" cx="32" cy="{y}" r="4.4"/>' for y in (28, 41)))


CANDS = {"a": ("올리브 타일 t:", a_olive), "b": ("종이 타일 t:", b_paper), "c": ("두 점만", c_colon), "d": ("톱니 둘", d_gears),
         "e": ("밤 바탕 t:", e_night), "f": ("종이 더미 위 :", f_pile), "g": ("접힌 종이 + 두 점", g_fold)}
PICK = "a"


def fav16_a():
    """16px 전용(올리브 타일 t:): 픽셀 격자에 맞춰 굵게 다시 그림. t 줄기 2px·가로대 1.5px, ":" 점 2.5px"""
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><rect width="16" height="16" rx="3.5" fill="#4d5c2c"/>'
            '<path fill="#f6f3e9" d="M4 2.5H6V5H8V6.6H6V10.4Q6 11.4 7 11.4H8V13H6.6Q4 13 4 10.6V6.6H2.8V5H4Z"/>'
            '<circle fill="#cfd7a6" cx="11.2" cy="6.4" r="1.35"/><circle fill="#cfd7a6" cx="11.2" cy="11.6" r="1.35"/></svg>')


def maskable(fn):
    """안드로이드 마스커블·아이폰 홈 화면: 가장자리까지 채우고 그림은 가운데 80% 안(64 → 51.2) — 원래 그림을 0.8배로"""
    inner = fn(True).split(">", 1)[1]  # 바탕 rect를 떼고
    bg = fn(True).split(">", 1)[0] + ">"
    return svg(bg + f'<g transform="translate(6.4 6.4) scale(.8)">{inner}</g>')


def write_og_gears():
    """공유 이미지용 톱니 둘(viewBox 100, 밝은 올리브, 구멍 = 밤 바탕). 둘째는 반 이만큼 돌려 이가 엇갈리게"""
    sys.path.insert(0, str(HERE.parent))
    from build_landing import GEAR, RC, _gear_path
    d = _gear_path(GEAR[0], GEAR[1])
    for name, rot in (("og-gear.svg", 0), ("og-gear2.svg", 180 / GEAR[0])):
        body = (f'<g fill="{OLI_L}" transform="rotate({rot} 50 50)"><path d="{d}"/><circle cx="50" cy="50" r="{RC}"/>'
                f'<circle fill="{NIGHT}" cx="50" cy="50" r="11"/></g>')
        (HERE / name).write_text(svg(body, 100), encoding="utf-8")


def write_pick():
    fn = CANDS[PICK][1]
    (STATIC / "favicon.svg").write_text(svg(fn()), encoding="utf-8")
    (STATIC / "favicon-16.svg").write_text(fav16_a(), encoding="utf-8")
    (STATIC / "apple-touch-icon.svg").write_text(svg(fn(True)), encoding="utf-8")  # 아이폰이 둥근 사각형으로 깎는다
    (HERE / "icon-maskable.svg").write_text(maskable(fn), encoding="utf-8")  # 192·512 원본(정적 파일로는 싣지 않음)


def write_all(out):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for k, (_name, fn) in CANDS.items():
        (out / f"{k}.svg").write_text(svg(fn()), encoding="utf-8")
        (out / f"{k}-full.svg").write_text(svg(fn(True)), encoding="utf-8")
        (out / f"{k}-mask.svg").write_text(maskable(fn), encoding="utf-8")
    (out / "a-16.svg").write_text(fav16_a(), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--all":
        write_all(sys.argv[2])
    elif len(sys.argv) > 1 and sys.argv[1] == "--og":
        write_og_gears()
    else:
        write_pick()
        write_og_gears()
