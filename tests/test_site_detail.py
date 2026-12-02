"""상세 본문 가독성 개선(2026-12-02, 시안 R): 1단계(빌드만) 막대 정렬·비례 타임라인·전후 점·영상 구간 한 줄·중복 제거·핵심 수치 순서·
그림 출처 매체 이름, 2단계(선택 칸) glance·section.figures 렌더링, 칸이 없으면 출력이 바이트까지 같음. 임시 폴더만 쓴다."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "site" / "site.json"
R_PICK = ROOT / "tests" / "fixtures" / "site_detail" / "r_pick.json"
sys.path.insert(0, str(ROOT / "site_src"))
import build as B  # noqa: E402
import build_figs as F  # noqa: E402


def base_data() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def build_with(tmp: Path, data: dict, name: str) -> Path:
    d = tmp / name
    d.mkdir()
    (d / "site.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(FIXTURE.parent / "slides", d / "slides")
    B.build(str(d / "site.json"), str(d / "site"), "/preview/x/")  # 미리보기 base: 관리 영역 빌드 없이
    return d / "site"


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def topic(site: Path, tid: str) -> str:
    return (site / "topic" / tid / "index.html").read_text(encoding="utf-8")


def text(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def sec(html: str, i: int) -> str:
    return re.search(rf'<section class="sec" id="sec-{i}".*?</section>', html, re.S).group(0)


FIGS = {  # w41-one 절 0(단락 2개)에 붙일 그림: 유형마다 하나
    "compare": {"kind": "compare", "after": 0, "title": "성공률과 비용", "note": "작업당 추정", "cols": ["성공률", "비용"], "refs": ["s1"],
                "rows": [{"label": "A", "values": ["62.5%", "1.10달러"]}, {"label": "B", "values": ["61.4%", "0.19달러"], "em": True}]},
    "funnel": {"kind": "funnel", "after": 1, "title": "531건 중 331건", "refs": ["s1"],
               "rows": [{"label": "전체", "values": ["531건"]}, {"label": "맞음", "values": ["522건"]}, {"label": "실패", "values": ["331건"], "em": True}]},
    "share": {"kind": "share", "after": 1, "title": "위반 비율", "refs": ["s1"], "rows": [{"label": "전체", "values": ["15.7%"]}, {"label": "송장", "values": ["40.3%"], "em": True}]},
    "scale": {"kind": "scale", "after": 1, "title": "퍼플렉시티", "refs": ["s1"],
              "rows": [{"label": "GPT-3.5", "values": ["0.99"]}, {"label": "GPT-4", "values": ["0.91"]}, {"label": "내부", "values": ["0.73"], "em": True}]},
    "rank": {"kind": "rank", "after": 1, "title": "범위를 벗어난 비율", "refs": ["s1"],
             "rows": [{"label": "작은 값", "values": ["0.07%"], "em": True}, {"label": "큰 값", "values": ["49.5%"]}, {"label": "영", "values": ["0%"]}]},
    "change": {"kind": "change", "after": 1, "title": "대응 시간", "refs": ["s1"], "rows": [{"label": "평균 대응", "values": ["38분", "89초"]}]},
    "facts": {"kind": "facts", "after": 1, "title": "1회 실행", "refs": ["s1"], "rows": [{"label": "비용", "values": ["120만 달러"]}, {"label": "규모", "values": ["5만3100건"]}]},
}
GLANCE = [{"lead": "150ms", "text": "Decision API 응답", "refs": ["s1"]}, {"lead": "3단계", "text": "새 추론 단계", "refs": ["s3", "s2"]}]


def injected() -> dict:
    d = base_data()
    one = next(t for t in d["topics"] if t["id"] == "w41-one")
    one["sections"][0]["figures"] = list(FIGS.values()) + [{"kind": "compare", "after": 0, "title": "깨진 그림", "refs": ["s1"], "cols": ["x"], "rows": [{"label": "a"}]}]
    long = next(t for t in d["topics"] if t["id"] == "w41-long")
    long["glance"] = GLANCE
    long["sections"][2]["figures"] = [{"kind": "date", "after": 0, "title": "목표일", "refs": ["s5"], "rows": [{"label": "패치 목표일", "values": ["2026-09-30"]}]}]
    long["sections"][1]["figures"] = [{"kind": "rank", "after": 0, "title": "도식 뒤", "refs": ["s6"], "rows": [{"label": "x", "values": ["1"]}, {"label": "y", "values": ["2"]}]}]
    return d


@pytest.fixture(scope="module")
def sites(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("detail")
    empty = base_data()
    for t in empty["topics"]:
        t["glance"] = []
        for s in t["sections"]:
            s["figures"] = []
    return {"base": build_with(tmp, base_data(), "base"), "empty": build_with(tmp, empty, "empty"), "r": build_with(tmp, injected(), "r")}


# ---------- 칸이 없거나 비면 1단계 출력과 바이트까지 같음 ----------
def test_absent_or_empty_fields_give_identical_site(sites):
    assert tree(sites["empty"]) == tree(sites["base"])


def test_fields_change_only_their_topic_pages(sites):
    a, b = tree(sites["base"]), tree(sites["r"])
    assert a.keys() == b.keys()
    assert sorted(k for k in a if a[k] != b[k]) == ["topic/w41-long/index.html", "topic/w41-one/index.html"]


# ---------- 2단계: 그림 유형 ----------
def test_each_figure_kind_renders_after_its_paragraph(sites):
    s0 = sec(topic(sites["r"], "w41-one"), 0)
    order = re.findall(r'<p class="dp">|<figure class="dg fg-(\w+)">', s0)
    assert order == ["", "compare", "", "funnel", "share", "scale", "rank", "change", "facts"]  # 단락 0 → compare, 단락 1 → 나머지(순서 그대로)
    assert "깨진 그림" not in s0  # 모양이 어긋난 그림은 건너뜀(쪽은 그대로)
    cmp_ = re.search(r'<figure class="dg fg-compare">.*?</figure>', s0, re.S).group(0)
    assert '<span class="fg-cp-h">성공률</span>' in cmp_ and 'class="fg-cp-r em"' in cmp_ and "62.5%" in cmp_ and "1.10달러" in cmp_
    assert 'style="width:62.5%"' in cmp_ and 'style="width:100.0%"' in cmp_  # % 열은 100% 대비, 나머지 열은 그 열 최댓값 대비
    assert '<p class="dg-c">작업당 추정</p>' in cmp_
    fn = re.search(r'<figure class="dg fg-funnel">.*?</figure>', s0, re.S).group(0)
    assert re.findall(r'class="fg-fn-b" style="width:([\d.]+)%"', fn) == ["100.0", "98.3", "62.3"]
    rk = re.search(r'<figure class="dg fg-rank">.*?</figure>', s0, re.S).group(0)
    assert re.findall(r'fg-rk-v num">([^<]+)<', rk) == ["49.5%", "0.07%", "0%"] and 'class="fg-rk em"' in rk  # 값 큰 순서
    sc = re.search(r'<figure class="dg fg-scale">.*?</figure>', s0, re.S).group(0)
    assert re.findall(r'fg-sc-v num">([^<]+)<', sc) == ["0.73", "0.91", "0.99"] and "100%" not in sc  # % 아닌 값은 축 글자 없음
    sh = re.search(r'<figure class="dg fg-share">.*?</figure>', s0, re.S).group(0)
    assert "100%" in sh and 'style="width:40.3%"' in sh
    ch = re.search(r'<figure class="dg fg-change">.*?</figure>', s0, re.S).group(0)
    assert re.search(r"38분</span><span class=\"fg-ch-ar\"[^>]*>→</span><span class=\"num fg-ch-z\">89초", ch)
    fx = re.search(r'<figure class="dg fg-facts">.*?</figure>', s0, re.S).group(0)
    assert "<dt>비용</dt>" in fx and "5만3100건" in text(fx)


def test_figure_after_visual_when_both_follow_first_paragraph(sites):
    s1 = sec(topic(sites["r"], "w41-long"), 1)
    assert re.findall(r'<p class="dp">|<figure class="dg ([\w-]+)">', s1) == ["", "dg-bars", "fg-rank"]


def test_date_figure_is_ghost_point_in_events_timeline(sites):
    s2 = sec(topic(sites["r"], "w41-long"), 2)
    rows = re.findall(r'<li class="fg-tl( ghost)?" style="--gap:(\d+)px"><span class="fg-tl-d num">([\d.]+)</span>', s2)
    assert [(g, d) for g, _, d in rows] == [("", "9.22"), ("", "9.29"), (" ghost", "9.30"), ("", "10.2")]
    assert "패치 목표일" in s2 and "<figure class=\"dg fg-date\"" not in s2


def test_date_figure_ignored_without_events_visual(sites):
    d = base_data()
    one = next(t for t in d["topics"] if t["id"] == "w41-one")
    one["sections"][0]["figures"] = [{"kind": "date", "after": 0, "title": "x", "refs": ["s1"], "rows": [{"label": "목표", "values": ["2026-10-01"]}]}]
    B.load(d)
    B.C.srcs, B.C.nums = {s["id"]: s for s in one["sources"]}, B.src_order(one)
    assert "목표" not in F.section_inner(one, one["sections"][0], 0, iter(range(1, 99)))


# ---------- 2단계: 한눈에(glance) = 핵심 수치 뒤쪽 줄, 인용 번호 ----------
def test_glance_lines_join_head_figures_without_label(sites):
    h = topic(sites["r"], "w41-long")
    assert "한눈에" not in h and 'class="glance' not in h and 'class="gl"' not in h  # 따로 그리는 블록·라벨 없음
    body = h[h.index('<div class="paper-body">'):]
    assert body.startswith('<div class="paper-body"><section class="sec"')  # 본문은 바로 절부터
    figs = re.search(r'<dl class="figs n(\d)">(.*?)</dl>', h, re.S)
    vals = re.findall(r'<dt class="fig-v num">(.*?)</dt>', figs.group(2))
    base = re.findall(r'<dt class="fig-v num">(.*?)</dt>', re.search(r'<dl class="figs n\d">(.*?)</dl>', topic(sites["base"], "w41-long"), re.S).group(1))
    assert vals[:len(base)] == base and [text(v) for v in vals[len(base):]] == ["3단계"]  # 기존 줄 뒤에 같은 모양으로(150ms는 이미 핵심 수치 값이라 뺌)
    assert figs.group(1) == str(len(vals))
    last = re.findall(r'<div class="fig">.*?</div>', figs.group(2), re.S)[-1]
    assert "새 추론 단계" in text(last) and len(re.findall(r'aria-label="출처 \d+"', last)) == 2  # 라벨 끝 근거 번호


def test_head_lines_dedupe_and_cap():
    t = {"summary": "", "head_tiles": [{"value": "~12점", "label": "a", "refs": []}, {"value": "3개", "label": "b", "refs": []}],
         "glance": [{"lead": "12 점", "text": "겹침", "refs": []}, {"lead": "51.2% → 90.5%", "text": "c", "refs": []}, {"lead": "x", "text": ""},
                    {"lead": "1", "text": "d", "refs": []}, {"lead": "2", "text": "e", "refs": []}, {"lead": "3", "text": "f", "refs": []}]}
    assert [x["value"] for x in F.head_lines(t)] == ["~12점", "3개", "51.2% → 90.5%", "1", "2"]


def test_pair_value_keeps_sign_with_second_value():
    B.load(base_data())
    one = next(t for t in B.C.topics.values())
    B.C.srcs, B.C.nums = {s["id"]: s for s in one["sources"]}, B.src_order(one)
    h = B.tile_html({"value": "73.9% vs 72.8%", "label": "l", "refs": []}, one, iter(range(1, 9)))
    assert 'vs</span>&nbsp;<span class="nb">72.8%</span>' in h


def test_citation_ids_unique_and_in_document_order(sites):
    for tid in ("w41-long", "w41-one"):
        ids = [int(x) for x in re.findall(r'<span class="cite" id="c-(\d+)"', topic(sites["r"], tid))]
        assert ids == list(range(1, len(ids) + 1))
        tips = re.findall(r'id="tip-(\d+)"', topic(sites["r"], tid))
        assert len(tips) == len(set(tips)) == len(ids)


# ---------- 1단계: 빌드만 ----------
def test_bars_sorted_one_line_with_source_outlet(sites):
    s1 = sec(topic(sites["base"], "w41-long"), 1)
    assert re.findall(r'<span class="fg-rk-l">([^<]+)</span>', s1) == ["Jeeves", "Jev", "Luna", "Orbit"]
    assert re.findall(r'fg-rk-v num">([^<]+)<', s1) == ["93.5%", "86.6%", "81.2%", "79%"]
    assert re.search(r'<p class="dg-s">출처 <span class="cite".*</span> <span class="dg-sn">[^<]+</span></p>', s1)


def test_bars_sort_keeps_before_after_pairs():
    items = [{"label": "3월", "value": "23", "baseline": True}, {"label": "10월", "value": "46"}, {"label": "3월b", "value": "13", "baseline": True}, {"label": "10월b", "value": "35"}]
    assert F.paired(items) and not F.paired([{"value": 1}, {"value": 2, "baseline": True}]) and not F.paired(items[:3])


def test_events_become_proportional_timeline_capped(sites):
    s2 = sec(topic(sites["base"], "w41-long"), 2)
    gaps = [int(x) for x in re.findall(r'style="--gap:(\d+)px"', s2)]
    assert gaps[0] == 0 and all(0 < g <= 60 for g in gaps[1:]) and gaps[1] > gaps[2]  # 7일 > 3일
    assert '<span class="ev-prev">지난 토픽</span>' in s2 and 'class="dg dg-events"' in s2


def test_video_segments_one_line_and_deduplicated(sites, tmp_path):
    d = base_data()
    long = next(t for t in d["topics"] if t["id"] == "w41-long")
    long["sections"][3]["video_secs"] = [{"sec": 110, "label": "문제 제기"}, {"sec": 300, "label": "새 구간"}]
    h = topic(build_with(tmp_path, d, "vs"), "w41-long")
    assert re.findall(r'&amp;t=(\d+)s"', sec(h, 3)) == ["110", "300"]
    assert re.findall(r'class="vs-a[^"]*" href="[^"]*&amp;t=(\d+)s"', sec(h, 4)) == ["920"]  # 110은 절 3에서 이미 나옴
    assert sec(h, 4).count('<p class="vs"><span class="vs-k">영상</span><span class="vs-l">') == 1


def test_two_percent_column_table_becomes_dumbbell(tmp_path):
    d = base_data()
    other = next(t for t in d["topics"] if t["id"] == "w40-other")
    other["sections"][0]["visual"] = {"type": "table", "title": "점수", "columns": ["벤치", "지금", "다음", "참고"], "refs": ["s1"], "note": "자체 평가",
                                      "rows": [["X", "52.6%", "77%", "별도 48.45%"], ["Y", "73.5%", "79.1%", ""]]}
    h = sec(topic(build_with(tmp_path, d, "db"), "w40-other"), 0)
    assert 'class="dg dg-db"' in h and "<table" not in h
    assert re.findall(r'class="fg-db-a" style="left:([\d.]+)%', h) == ["52.6", "73.5"] and h.count('class="fg-db-n"') == 1
    assert "참고: 별도" in h and '<p class="dg-s">자체 평가' in h


def test_other_tables_stay_tables(sites):
    assert "<table" in sec(topic(sites["base"], "w40-other"), 0)


def test_head_tiles_highlight_values_first():
    t = {"summary": "요약 ==정확도 93.5%==와 ==지연 0.3초==", "head_tiles": [{"value": "150ms"}, {"value": "~0.3초"}, {"value": "93.5%"}, {"value": "MIT"}]}
    assert [x["value"] for x in F.tile_order(t)] == ["~0.3초", "93.5%", "150ms", "MIT"]


@pytest.mark.parametrize("s,n", [("62.5%", 62.5), ("5만3100건", 53100), ("1.2만", 12000), ("$3", 3), ("1,318", 1318), ("-19", -19), ("1.10달러", 1.1), ("없음", 0)])
def test_num_reads_source_strings(s, n):
    assert F.num(s) == n


def test_r_pick_fixture_builds_every_kind_used():
    """시안 R에서 고른 그림(tests/fixtures/site_detail/r_pick.json)이 스키마 칸 그대로 그려진다(빠진 그림 0)."""
    r = json.loads(R_PICK.read_text(encoding="utf-8"))
    kinds = {f["kind"] for x in r.values() for fs in x["figures"].values() for f in fs}
    assert kinds == {"compare", "funnel", "share", "scale", "rank", "date", "facts"}
    for x in r.values():
        for fs in x["figures"].values():
            for f in fs:
                if f["kind"] != "date":
                    assert F.FIG[f["kind"]](copy.deepcopy(f))


# ---------- 숨긴 토픽(hidden): 쪽은 같은 주소에, 목록·이전·다음·위치 표시에는 없음, 검색 제외 ----------
def test_hidden_topic_page_only(tmp_path):
    d = base_data()
    w = next(w for w in d["weeks"] if w["id"] == "2026-w41")
    t = next(t for t in d["topics"] if t["id"] == "w41-mid")
    t["hidden"] = True
    w["topic_ids"].remove("w41-mid")
    w["topic_count"] = len(w["topic_ids"])
    site = build_with(tmp_path, d, "hidden")
    h = topic(site, "w41-mid")
    assert '<meta name="robots" content="noindex">' in h and '<span class="pos num"></span>' in h and 'class="next"' not in h
    assert re.search(r'<a class="back" href="/preview/x/week/2026-w41/">', h)  # 그 주 목록(행 앵커 없음)
    for rel in ("index.html", "week/2026-w41/index.html", "topic/w41-long/index.html", "topic/w41-one/index.html", "week/index.html"):
        assert "/topic/w41-mid/" not in (site / rel).read_text(encoding="utf-8"), rel
    sys.path.insert(0, str(ROOT / "site_src"))
    import check

    assert all("w41-mid" not in p["path"] for p in check.pick_pages(d))  # 브라우저 관문의 종이 흐름 대상에서도 빠짐


def test_no_hidden_field_no_noindex(sites):
    assert not any("noindex" in p.read_text(encoding="utf-8") for p in sites["base"].rglob("*.html"))


def test_check_detail_figs_catches_unsorted_bars_and_repeated_segments(tmp_path):
    import check_public as cp

    def run(html):
        (tmp_path / "topic" / "x").mkdir(parents=True, exist_ok=True)
        (tmp_path / "topic" / "x" / "index.html").write_text(html, encoding="utf-8")
        res = []
        cp.check_detail_figs(lambda n, ok, d="": res.append(ok), tmp_path, {"topics": [{"id": "x"}]}, lambda s, f: str(f))
        return res[0]
    bar = '<figure class="dg dg-bars"><li class="fg-rk"><span class="fg-rk-v num">{}</span></li><li class="fg-rk"><span class="fg-rk-v num">{}</span></li></figure>'
    vs = '<a class="vs-a" href="u&amp;t=110s"></a>'
    assert run(bar.format("9%", "3%")) and not run(bar.format("3%", "9%")) and not run(vs + vs)


def test_open_paren_stays_with_long_hyphen_word():
    """35em 폭에서 WebKit이 'VLA(' 뒤에서 형광 줄을 갈랐다(관문 4, w42-gemini-4-argon-launch 1280). 괄호 안이 20자를 넘으면 '(' + 첫 조각을 묶는다."""
    assert '<span class="nb">(Vision-</span>' in B.nb_tokens("VLA(Vision-Language-Action) 모델")
    assert B.nb_tokens("모델(GPT-4) 비교") == '모델<span class="nb">(GPT-4)</span> 비교'
