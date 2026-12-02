"""작성자 선택 칸 figures(2026-12-02 상세 본문 R 2단계)와 핵심 수치('한눈에'를 합친 head_tiles): 스키마, 코드 검사 V1~V5·T1~T3(틀린 입력을 버림), 저장·내보내기."""

from __future__ import annotations

import json

from tests.conftest import FakeTransport, make_ctx, response
from trendsit.brief import aliases as al
from trendsit.brief import figures as fg
from trendsit.brief import write as wr
from trendsit.brief.briefing import _add_figures
from trendsit.brief.evidence import EvidenceItem, Member
from trendsit.brief.select import Applied
from trendsit.core import config
from trendsit.core.artifacts_brief import TopicPage

P0 = "GPT-6 Astra는 성공률 62.5%, 작업당 비용 1.10달러였고 GPT-6.1 Sol은 61.4%, 0.19달러였다."
P1 = "전체 531건 중 522건이 올바른 식당을 골랐지만 331건은 근거 파일을 명시하지 않아 실패했다."
P2 = "평균 대응 시간이 38분에서 89초로 줄었다."


def sec(text: str, refs=("it:1#s1",), **over) -> dict:
    return {"heading": "요점", "paragraphs": [{"text": text, "refs": list(refs)}], "visual": "none", "bars": None, "table": None,
            "tiles": [], "events": None, "slide": None, "slide_caption": "", "video_secs": [], "check": False} | over


def compare(**over) -> dict:
    return {"quotes": ["GPT-6 Astra는 성공률 62.5%, 작업당 비용 1.10달러였고 GPT-6.1 Sol은 61.4%, 0.19달러였다"], "kind": "compare",
            "after": 0, "title": "성공률은 비슷, 작업당 비용은 1.10달러와 0.19달러", "note": "", "cols": ["성공률", "작업당 비용"],
            "rows": [{"label": "GPT-6 Astra", "values": ["62.5%", "1.10달러"], "em": False},
                     {"label": "GPT-6.1 Sol", "values": ["61.4%", "0.19달러"], "em": True}], "refs": ["it:1#s1"]} | over


def page(figs0=(), glance=(), tiles=()) -> TopicPage:
    return TopicPage.model_validate({
        "head_tiles": list(tiles),
        "sections": [sec(P0, figures=list(figs0)), sec(P1, refs=("it:2#s1",)), sec(P2, refs=("it:3#s1",))],
        "glance": list(glance), "summary": "ShellBench 결과가 나왔다. ==331건==이 실패했다.", "title": "t", "log": "l", "attention": False})


def test_old_page_json_without_new_fields_loads_with_empty_lists():
    p = TopicPage.model_validate({"head_tiles": [], "sections": [sec(P0)], "summary": "s", "title": "t", "log": "l", "attention": False})
    assert p.glance == [] and p.sections[0].figures == []
    out, dropped = fg.screen(p, 3, 4)
    assert out is p and dropped == []


def tile(value: str, label: str = "실패", refs=("it:2#s1",)) -> dict:
    return {"value": value, "label": label, "note": "", "refs": list(refs)}


def test_valid_figure_and_tile_are_kept():
    out, dropped = fg.screen(page([compare()], tiles=[tile("331건", "근거 파일 미명시로 실패")]), 3, 5)
    assert dropped == [] and len(out.sections[0].figures) == 1 and len(out.head_tiles) == 1


def test_v1_quote_not_in_body_is_dropped():
    out, dropped = fg.screen(page([compare(quotes=["GPT-6 Astra의 성공률은 62.5%로 가장 높았다"])]), 3, 4)
    assert out.sections[0].figures == [] and any("V1" in e for e in dropped[0]["errors"])


def test_v1_quote_from_evidence_text_is_accepted_with_its_ref():
    """근거 원문(pack)의 부분 문자열인 인용도 통과(사용자 기준 '본문/근거'). refs는 그 근거 id여야 함."""
    class It:
        text = "GPT-6 Astra의 성공률은 62.5%, 작업당 비용은 1.10달러다. GPT-6.1 Sol은 61.4%, 0.19달러다."
    q = ["GPT-6 Astra의 성공률은 62.5%, 작업당 비용은 1.10달러다. GPT-6.1 Sol은 61.4%, 0.19달러다"]
    out, dropped = fg.screen(page([compare(quotes=q, refs=["it:9#s2"])]), 3, 4, {"it:9#s2": [It()]})
    assert len(out.sections[0].figures) == 1 and dropped == []
    out, dropped = fg.screen(page([compare(quotes=q, refs=["it:2#s1"])]), 3, 4, {"it:9#s2": [It()]})
    assert out.sections[0].figures == [] and "V3" in dropped[0]["errors"][0]


def test_v2_number_not_in_quotes_is_dropped():
    """값끼리 계산한 새 수치(제목의 '0.91달러 차이')를 버린다."""
    out, dropped = fg.screen(page([compare(title="작업당 비용 0.91달러 차이")]), 3, 4)
    assert out.sections[0].figures == [] and any("V2" in e and "0.91" in e for e in dropped[0]["errors"])


def test_v3_ref_outside_quoted_paragraph_is_dropped():
    out, dropped = fg.screen(page([compare(refs=["it:2#s1"])]), 3, 4)
    assert out.sections[0].figures == [] and any("V3" in e for e in dropped[0]["errors"])


def test_v4_shape_errors_are_dropped():
    bad_after = compare(after=3)
    bad_cols = compare(rows=[{"label": "a", "values": ["62.5%"], "em": False}, {"label": "b", "values": ["61.4%"], "em": False}])
    share_over = {"quotes": [P1.rstrip(".")], "kind": "share", "after": 0, "title": "실패", "note": "",
                  "cols": [], "rows": [{"label": "실패", "values": ["331건"], "em": False}], "refs": ["it:2#s1"]}
    date_no_events = {"quotes": [P2.rstrip(".")], "kind": "date", "after": 0, "title": "날짜", "note": "", "cols": [],
                      "rows": [{"label": "x", "values": ["2026-11-38"], "em": False}], "refs": ["it:3#s1"]}
    for f in (bad_after, bad_cols):
        out, dropped = fg.screen(page([f]), 3, 4)
        assert out.sections[0].figures == [] and any("V4" in e for e in dropped[0]["errors"]), f
    p = TopicPage.model_validate({
        "head_tiles": [], "sections": [sec(P0), sec(P1, refs=("it:2#s1",), figures=[share_over]),
                                       sec(P2, refs=("it:3#s1",), figures=[date_no_events])],
        "summary": "s", "title": "t", "log": "l", "attention": False})
    out, dropped = fg.screen(p, 3, 4)
    assert [len(s.figures) for s in out.sections] == [0, 0, 0] and len(dropped) == 2


def test_v4_same_values_as_section_table_are_dropped():
    tbl = {"title": "표", "note": "", "columns": ["모델", "성공률", "비용"], "rows": [["GPT-6 Astra", "62.5%", "1.10달러"],
                                                                           ["GPT-6.1 Sol", "61.4%", "0.19달러"]], "refs": ["it:1#s1"]}
    p = TopicPage.model_validate({"head_tiles": [], "sections": [sec(P0, visual="table", table=tbl, figures=[compare()])],
                                  "summary": "s", "title": "t", "log": "l", "attention": False})
    out, dropped = fg.screen(p, 3, 4)
    assert out.sections[0].figures == [] and "표·막대" in dropped[0]["errors"][0]


def test_v5_value_not_verbatim_is_dropped():
    """'1.10달러'를 '$1.10'으로 바꾼 값(숫자는 같아 V2는 통과)을 V5가 잡는다."""
    rows = [{"label": "GPT-6 Astra", "values": ["62.5%", "$1.10"], "em": False},
            {"label": "GPT-6.1 Sol", "values": ["61.4%", "0.19달러"], "em": True}]
    out, dropped = fg.screen(page([compare(rows=rows)]), 3, 4)
    assert out.sections[0].figures == [] and any("V5" in e for e in dropped[0]["errors"])


def test_change_figure_and_page_cap():
    ch = {"quotes": [P2.rstrip(".")], "kind": "change", "after": 0, "title": "평균 대응 시간", "note": "", "cols": [],
          "rows": [{"label": "평균 대응 시간", "values": ["38분", "89초"], "em": False}], "refs": ["it:1#s1"]}
    p = page([compare(), ch])
    # ch의 인용(P2)은 셋째 절 단락이라 근거가 it:3#s1. it:1#s1이면 V3
    out, dropped = fg.screen(p, 3, 4)
    assert len(out.sections[0].figures) == 1 and "V3" in dropped[0]["errors"][0]
    ok = ch | {"refs": ["it:3#s1"]}
    out, dropped = fg.screen(page([compare(), ok]), 1, 4)  # 상한 1개 → 앞의 것만
    assert len(out.sections[0].figures) == 1 and "상한" in dropped[0]["errors"][0]


def test_key_figure_rules():
    """T1 숫자 없는 값, T2 라벨에 근거·본문에 없는 숫자, T3 같은 값 반복(공백·~ 무시)·상한 5줄."""
    tiles = [tile("331건"), tile("품질 차이 소멸", "품질"), tile("38분 → 89초", "대응 시간 96% 단축", ("it:3#s1",)),
             tile("38분 → 89초", "평균 대응 시간", ("it:3#s1",)), tile("~331 건"),
             tile("62.5% vs 61.4%", "성공률", ("it:1#s1",)), tile("522건", "올바른 식당"), tile("531건", "전체"),
             tile("1.10달러", "GPT-6 Astra 작업당 비용", ("it:1#s1",)), tile("0.19달러", "GPT-6.1 Sol 작업당 비용", ("it:1#s1",))]
    out, dropped = fg.screen(page(tiles=tiles), 0, 5)
    assert [t.value for t in out.head_tiles] == ["331건", "38분 → 89초", "62.5% vs 61.4%", "522건", "531건"]
    why = {d["where"]: d["errors"][0][:2] for d in dropped}
    assert why == {"head_tiles[1]": "T1", "head_tiles[2]": "T2", "head_tiles[4]": "T3", "head_tiles[8]": "T3", "head_tiles[9]": "T3"}


def test_highlight_marks_are_ignored_in_body():
    out, dropped = fg.screen(page(tiles=[tile("331건", "331건 실패")]), 0, 5)  # summary의 ==331건==이 실패했다(P1에는 "331건은")
    assert len(out.head_tiles) == 1, dropped


def test_add_figures_exports_only_when_present_and_maps_refs():
    p = page([compare()])
    sections = [{"heading": s.heading} for s in p.sections]
    _add_figures(p, sections, lambda ids: ["s1"] if "it:1#s1" in ids else [])
    assert "figures" in sections[0] and "figures" not in sections[1]
    f = sections[0]["figures"][0]
    assert f["kind"] == "compare" and f["refs"] == ["s1"] and f["rows"][1] == {"label": "GPT-6.1 Sol", "values": ["61.4%", "0.19달러"], "em": True}


def test_write_topic_drops_bad_figure_and_keeps_good_one(tmp_path):
    src = {"site": "Blog", "title": "글", "date": "2026-11-25"}
    member = Member("it:1", "text", "글", "", "", "high", [], [], src,
                    items=[EvidenceItem("it:1#s1", "it:1", "text", "claim", P0, src)])
    topic = Applied("t1", 1, True, [1], ["it:1"], "new", None, "", "비용")
    bad = compare(title="작업당 비용 0.91달러 차이")
    raw = {"head_tiles": [], "sections": [sec(P0, figures=[compare(), bad]), sec("둘째 요점이다.", figures=[]),
                                          sec("셋째 요점이다.")],
           "glance": [], "summary": "ShellBench 결과가 나왔다.", "title": "t", "log": "l", "attention": False}
    # 그림을 켠 경우의 코드 경로(운영 설정은 2026-12-02부터 그림 끔 page_max 0이라 여기서 3으로 켠다)
    cfg = _cfg(page_max=3)
    ctx = make_ctx(tmp_path, FakeTransport([response(json.dumps(raw, ensure_ascii=False))]), spec_cap=1.0)
    ctx.no_cache = True
    res = wr.write_topic(ctx, topic, {"it:1": member}, al.AliasTable([]), cfg, review=False)
    assert res.page is not None and len(res.page.sections[0].figures) == 1
    assert len(res.dropped_figures) == 1 and res.dropped_figures[0]["where"] == "sections[0].figures[1]"


def _cfg(page_max: int | None = None):
    cfg = config.load("brief.yaml")
    cfg = cfg.model_copy(update={"review": cfg.review.model_copy(update={"max_rounds": 1})})
    if page_max is not None:
        w = cfg.write
        cfg = cfg.model_copy(update={"write": w.model_copy(update={"figures": w.figures.model_copy(update={"page_max": page_max})})})
    return cfg


def test_figures_off_by_config_and_no_glance_in_schema(tmp_path):
    """운영 설정(그림 상한 0, 핵심 수치 5): 작성자 요청 스키마에 figures·glance 칸이 없고, 모델이 그래도 낸 그림·glance는 받지 않으며,
    핵심 수치는 숫자 있는 값만 5줄까지 남는다."""
    cfg = _cfg()
    assert cfg.write.figures.page_max == 0 and cfg.write.head_tiles_max == 5 and not hasattr(cfg.write.figures, "glance_max")
    src = {"site": "Blog", "title": "글", "date": "2026-11-25"}
    member = Member("it:1", "text", "글", "", "", "high", [], [], src,
                    items=[EvidenceItem("it:1#s1", "it:1", "text", "claim", P0, src)])
    topic = Applied("t1", 1, True, [1], ["it:1"], "new", None, "", "비용")
    gl = {"quotes": ["GPT-6 Astra는 성공률 62.5%, 작업당 비용 1.10달러였고"], "lead": "1.10달러", "text": "GPT-6 Astra 작업당 비용", "refs": ["it:1#s1"]}
    tiles = [tile(v, "x", ("it:1#s1",)) for v in ("62.5%", "1.10달러", "61.4%", "0.19달러", "비용 우위", "62.5%")]
    raw = {"head_tiles": tiles, "sections": [sec(P0, figures=[compare()]), sec("둘째 요점이다."), sec("셋째 요점이다.")],
           "glance": [gl], "summary": "ShellBench 결과가 나왔다.", "title": "t", "log": "l", "attention": False}
    tr = FakeTransport([response(json.dumps(raw, ensure_ascii=False))])
    ctx = make_ctx(tmp_path, tr, spec_cap=1.0)
    ctx.no_cache = True
    res = wr.write_topic(ctx, topic, {"it:1": member}, al.AliasTable([]), cfg, review=False)
    schema = json.dumps(tr.bodies[0]["response_format"], ensure_ascii=False)
    assert '"figures"' not in schema and '"glance"' not in schema and '"head_tiles"' in schema
    assert '"figures_max": 0' in tr.bodies[0]["messages"][1]["content"] or "figures_max: 0" in tr.bodies[0]["messages"][1]["content"]
    assert res.page is not None and all(not s.figures for s in res.page.sections) and res.page.glance == []
    assert [t.value for t in res.page.head_tiles] == ["62.5%", "1.10달러", "61.4%", "0.19달러"], res.dropped_figures
    assert {d["where"] for d in res.dropped_figures if d["kind"] == "head_tile"} == {"head_tiles[4]", "head_tiles[5]"}


def test_head_tiles_over_cap_are_trimmed_to_config_value():
    out, dropped = fg.screen(page(tiles=[tile(v, "x", ("it:1#s1",)) for v in ("62.5%", "1.10달러", "61.4%", "0.19달러", "331건", "522건")]), 0, 5)
    assert len(out.head_tiles) == 5 and dropped[0]["where"] == "head_tiles[5]" and "상한 5" in dropped[0]["errors"][0]
