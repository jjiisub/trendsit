"""2026-11-30 '확인 필요' 정책 (b): 사유 기록(check_records)·공개 조건·반복 판정·백필, 수치·문체 검사 오탐 수리.
수리 회귀는 배지 표본(design-round2/check_badge_samples.json)의 실제 발행본 페이지·근거(fixtures/check_policy)로 돈다."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trendsit.brief import check_records as cr
from trendsit.brief import checks
from trendsit.brief.check_backfill import backfill
from trendsit.brief.evidence import EvidenceItem
from trendsit.core.artifacts_brief import TopicPage
from trendsit.core.db import DB
from trendsit.core.numbers import extra_values, number_tokens, number_values

FIX = json.loads((Path(__file__).parent / "fixtures" / "check_policy" / "badge_samples.json").read_text(encoding="utf-8"))["cases"]


def case(cid: str) -> tuple[TopicPage, dict[str, list[EvidenceItem]]]:
    c = FIX[cid]
    pack = {i: [EvidenceItem(i, i.split("#")[0].split("@")[0], "text", x["kind"], x["text"], {}, x["value"], x["unit"]) for x in xs]
            for i, xs in c["evidence"].items()}
    return TopicPage.model_validate(c["page"]), pack


def para(page: TopicPage, i: int, j: int):
    return page.sections[i].paragraphs[j]


def flagged(page, pack, i, j) -> list[str]:
    p = para(page, i, j)
    return [f for f, _near in checks._numbers_ok(p.text, p.refs, pack, with_units=True)]


# ---------- 수치 검사 오탐 수리(표본의 실제 문장·근거) ----------
@pytest.mark.parametrize("cid,loc,fig", [
    ("B19", (3, 1), "2"),      # '2배' = twice as many
    ("B20", (1, 0), "3"),      # '3배 이상' = more than tripling
    ("B43", (2, 1), "2"),      # '2배 이상' = more than doubled(영상 전사)
    ("B56", (3, 1), "5"),      # '$5,000' 쉼표
    ("B34", (1, 1), "30"),     # 전사 '서른건'
    ("B36", (2, 0), "0.8B"),   # 모델명 'Qwen3.5-0.8B'
    ("B12", (1, 0), "7.97"),   # '7.97M' 접미사
    ("B12", (1, 0), "47.44"),
    ("B33", (2, 0), "1.8"),    # '1.8B'(올바른 표기)를 1.8로 읽던 오탐 → 힌트 1.8e+09의 원인
    ("B33", (2, 0), "3.25"),
])
def test_number_false_positives_fixed(cid, loc, fig):
    page, pack = case(cid)
    assert fig not in flagged(page, pack, *loc)


def test_korean_fraction_matches_english_one_fifth():
    page, pack = case("B79")  # '약 5분의 1 비용' = 'one-fifth'
    assert flagged(page, pack, 3, 0) == [] and flagged(page, pack, 3, 1) == []


def test_year_month_dates_are_not_decimals():
    page, pack = case("B07")
    out = [f for f, _ in checks._numbers_ok(page.summary, list(pack), pack, with_units=True)]
    assert not {"2025.11", "2026.6", "2026.9"} & set(out)


@pytest.mark.parametrize("cid,sec", [("B17", 1), ("B49", 3), ("B28", 4)])
def test_bar_values_with_korean_large_units(cid, sec):
    """'813'+단위 '억달러', '1만1900' 같은 막대 값은 근거의 813억달러·1만1900과 같은 값."""
    page, pack = case(cid)
    issues = [i for i in checks._check_numbers(page, pack) if i.loc.startswith(f"sections[{sec}].bars.items")]
    assert issues == []


def test_bar_values_with_m_unit_fixed():
    page, pack = case("B12")
    assert not [i for i in checks._check_numbers(page, pack) if i.loc.startswith("sections[1].bars.items")]


@pytest.mark.parametrize("cid,loc,fig", [
    ("B18", (2, 1), "97.17"),  # 근거에 없는 계산값(근거 약함): 계속 잡아야 함
    ("B38", (0, 0), "6"),      # '약 6개월 만' 계산값(근거 약함)
    ("B33r2", (2, 0), "1.8"),  # 수정자가 옮긴 '1.8e+09 버전'(사실 오류): 계속 잡아야 함
])
def test_real_mismatches_still_flagged(cid, loc, fig):
    page, pack = case(cid)
    assert fig in flagged(page, pack, *loc)


def test_hint_uses_evidence_notation_not_exponent():
    page, pack = case("B33r2")
    p = para(page, 2, 0)
    hints = [near for f, near in checks._numbers_ok(p.text, p.refs, pack, with_units=True) if f == "1.8"]
    assert hints and "e+" not in hints[0] and "1.8B" in hints[0]


# ---------- 문체 검사 수리 ----------
@pytest.mark.parametrize("cid,loc", [("B23", "sections[4].paragraphs[1]"), ("B51", "summary")])
def test_sentence_ending_with_parenthesis_is_da(cid, loc):
    page, pack = case(cid)
    assert not [i for i in checks._check_style(page, pack) if i.loc == loc and "'~다'" in i.comment]


def test_paren_with_evidence_id_still_rejected():
    assert not checks._ends_da("말했다(vd:1679@575)") and checks._ends_da("잡았다(예: robot 0.923).")


def test_eval_word_verbatim_in_evidence_is_allowed_but_not_otherwise():
    page, pack = case("B00")  # '획기적'이 근거 원문(it:3890#s11)에 그대로
    assert not [i for i in checks._check_style(page, pack) if i.loc == "sections[1].paragraphs[0]"]
    assert [i for i in checks._check_style(page) if i.loc == "sections[1].paragraphs[0]"]  # 근거 없이 보면 그대로 반려


# ---------- 공통 수치 함수 ----------
def test_number_helpers():
    assert number_values("1만1900명") == [11900] and number_values("1조500억개") == [1.05e12] and number_values("2만큼") == [2]
    assert extra_values("more than tripling") == [3] and extra_values("one-fifth the cost") == [0.2] and extra_values("버그 서른건") == [30]
    assert ("1.8B" in [t for _v, t in number_tokens("1.8B and 3.25B versions")])


# ---------- 사유 기록·공개 조건 ----------
def rec(origin, type_=None, sub="sections[0].paragraphs[1]", present=True):
    return cr.record(sub, origin, type_, "c", sub_loc=sub, still_present=present)


def test_public_condition():
    assert cr.is_public(rec("critic", "number_mismatch")) and cr.is_public(rec("critic", "overclaim"))
    assert not cr.is_public(rec("critic", "wrong_ref")) and not cr.is_public(rec("critic", "unsupported", present=False))
    assert not cr.is_public(rec("code", "number_mismatch")) and not cr.is_public(rec("visual_dropped"))
    assert cr.is_public(cr.record("summary", "critic_fail"))
    assert cr.load('["sections[0]"]')[0]["origin"] == "legacy" and not cr.is_public(cr.load('["summary"]')[0])


def test_public_marks_position_and_dropped_visual():
    page, _ = case("B12")
    recs = [rec("critic", "number_mismatch", "sections[0].paragraphs[0]"), rec("critic", "overclaim", "summary"),
            rec("critic", "unsupported", "sections[2].table.rows[1]"), rec("critic", "overclaim", "sections[1].heading")]
    settled = cr.settle(recs, page)  # sections[2]에 표가 없으면 그 지적은 남지 않음(지운 시각 요소)
    marks, failed = cr.public_marks(settled, page)
    assert marks[:2] == ["sections[0].paragraphs[0]", "summary"] and "sections[1].heading" in marks and not failed
    assert ("sections[2].heading" in marks) == (page.sections[2].visual == "table")


def test_repeat_key_separates_values_in_same_section():
    a = {"loc": "sections[1].paragraphs[0]", "type": "number_mismatch", "comment": "sections[1].paragraphs[0]의 '128K'가 없음"}
    b = a | {"comment": "sections[1].paragraphs[0]의 '256K'가 없음"}
    c = a | {"loc": "sections[1].paragraphs[1]"}
    assert len({cr.repeat_key(x) for x in (a, b, c)}) == 3


# ---------- 백필(verdicts 역추적) ----------
def _bf_db(tmp_path):
    db = DB(tmp_path / "t.db")
    c = db.conn
    page = FIX["B33"]["page"]
    c.execute("INSERT INTO weeks(week, start_day, end_day, status, current_run_id) VALUES ('2026-W46','a','b','published','r')")
    c.execute("INSERT INTO runs(id, kind, started_at, status) VALUES ('r','weekly','2026-11-16','ok')")
    c.execute("INSERT INTO topics(run_id, topic_id, week, cluster_ids_json, rank, lead, status, final_round, checks_json) "
              "VALUES ('r','w46-x','2026-W46','[]',1,1,'checked',2,'[\"sections[1]\", \"sections[2]\", \"head_tiles[0]\"]')")
    c.execute("INSERT INTO topic_pages(run_id, topic_id, round, page_json) VALUES ('r','w46-x',2,?)", (json.dumps(page),))
    issues = {"code": [{"loc": "sections[1].table", "type": "number_mismatch", "comment": "sections[1].table의 '145B'가 없음"}],
              "critic": [{"loc": "sections[2].paragraphs[0]", "type": "number_mismatch", "comment": "1.8e+09로 씀"}]}
    for rnd, chk in ((1, "code"), (2, "code"), (2, "critic")):
        c.execute("INSERT INTO verdicts(run_id, topic_id, round, checker, status, issues_json) VALUES ('r','w46-x',?,?,'reject',?)",
                  (rnd, chk, json.dumps(issues[chk])))
    c.execute("INSERT INTO steps(run_id, seq, t, kind, role, text, detail) VALUES ('r',1,'07:00','code','writer','x',?)",
              (json.dumps({"topic_id": "w46-x", "dropped_diagrams": [{"section": "sections[1]", "issue": "표 수치"}]}),))
    c.commit()
    return db


def test_backfill_dry_run_then_apply_is_idempotent(tmp_path):
    db = _bf_db(tmp_path)
    dry = backfill(db, apply=False)
    assert dry["stats"]["public_marks"] == 1 and dry["written"] == 0
    assert json.loads(db.conn.execute("SELECT checks_json FROM topics").fetchone()[0])[0] == "sections[1]"  # dry-run은 안 씀
    res = backfill(db, apply=True)
    recs = json.loads(db.conn.execute("SELECT checks_json FROM topics").fetchone()[0])
    assert res["public"][0]["marks"] == ["sections[2].paragraphs[0]"]
    assert {(r["loc"], r["origin"]) for r in recs} >= {("sections[1]", "code"), ("sections[1]", "visual_dropped"),
                                                        ("sections[2]", "critic"), ("head_tiles[0]", "visual_dropped")}
    assert backfill(db, apply=True)["stats"]["skipped_new_format"] == 1  # 두 번째는 건너뜀

