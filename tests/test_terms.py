"""용어 표기 조합 (d)(2026-11-30 조사, design-round2/terms): 음차 → 영문 치환 경계, 반쪽 표기 방지, 바뀌면 안 되는 것,
치환 뒤 남은 음차 탐지(수정 이슈 / 관리 화면 '표기 확인'), 지난 발행본 백필. 사례는 조사 문서의 실제 발행본 표기."""

from __future__ import annotations

from trendsit.brief import aliases as al
from trendsit.brief import checks, term_check
from trendsit.brief.evidence import EvidenceItem, Member
from trendsit.core import config
from trendsit.core.artifacts_brief import Para, Section, Table, TopicPage

CFG = config.load("brief.yaml")
TL = CFG.aliases.transliteration
WORDS = al.word_patterns(TL)


def sec(text="문장이다.", **over):
    base = dict(heading="절 제목", paragraphs=[Para(text=text, refs=["it:1#s1"])], visual="none", bars=None, table=None,
                tiles=[], events=None, slide=None, slide_caption="", video_secs=[], check=False)
    return Section(**(base | over))


def page(*texts, title="제목", summary="사건이다. 쟁점이다.", **over):
    return TopicPage(head_tiles=[], sections=[sec(t, **over) for t in texts], summary=summary, title=title, log="l", attention=False)


def fix(text: str) -> str:
    return checks.autofix(page(text), CFG, {}, [], set(), 10, WORDS)[0].sections[0].paragraphs[0].text


def pack(text: str) -> dict[str, list[EvidenceItem]]:
    return {"it:1#s1": [EvidenceItem("it:1#s1", "it:1", "text", "sentence", text, {"title": "t"})]}


# ---------- 바뀌어야 하는 것(조사 문서 사례) ----------
def test_digit_after_transliteration_is_converted():
    assert fix("큐원3.8-27B와 젬마4-31B를 비교했다.") == "Qwen3.8-27B와 Gemma4-31B를 비교했다."


def test_hyphen_compound_is_converted():
    assert fix("GPT-라이브-1.1과 MAI-베이스-2, SWE-벤치 점수다.") == "GPT-Live-1.1과 MAI-Base-2, SWE-bench 점수다."


def test_tool_list_from_published_topic():
    out = fix("Claude 코드, Codex, 헤르메스, 오픈클로, 파이를 하네스로 비교했다.")
    assert out == "Claude Code, Codex, Hermes, OpenClaw, 파이를 하네스로 비교했다."  # 파이는 사전 밖(일반 낱말과 겹침) → 탐지 대상


def test_half_forms_become_full_names():
    assert fix("제미나이 4 카본과 Gemini 4 카본은 같다.") == "Gemini 4 Carbon과 Gemini 4 Carbon은 같다."
    assert fix("클로드 코드는 엔트로픽 제품이고 구글은 엔비디아급 칩을 쓴다.") == "Claude Code는 Anthropic 제품이고 Google은 NVIDIA급 칩을 쓴다."


def test_half_form_is_never_the_canonical_target():
    """write._canon_translit: '클로드 코드'(사전 낱말만 바꾼 'Claude 코드')가 목표 표기가 되면 영문 'Claude Code'까지 반쪽으로 바뀌었다."""
    assert al.to_original("클로드 코드", TL) == "Claude Code"
    assert al.english_target("제미나이 4 뭐뭐", TL) is None  # 다 못 바꾸면 이름 패턴을 만들지 않는다
    assert al.english_target("큐원3.8-27B", TL) == "Qwen3.8-27B"


def test_normalize_makes_english_canonical_for_korean_only_name():
    ms = [Member("it:1", "text", "", "", "", "high", ["큐원3.8-27B"], [], {})]
    rows = al.build(ms, config.KeywordsConfig(keywords=[], exclude=[]), fuzz_min=90, translit=TL).rows
    assert ("Qwen3.8-27B", "큐원3.8-27B") in {(r.canonical, r.alias) for r in rows if r.status == "approved"}


def test_writer_aliases_carry_korean_to_english_pairs():
    ms = [Member("it:1", "text", "", "", "", "high", [], [], {},
                 items=[EvidenceItem("it:1#s1", "it:1", "text", "sentence", "엔트로픽의 클로드 코드와 삼성전자", {})])]
    pairs = al.dict_pairs(" ".join(it.text for m in ms for it in m.items), TL)
    assert pairs["Anthropic"] == ["엔트로픽"] and pairs["Claude Code"] == ["클로드 코드"] and "Samsung" not in pairs


# ---------- 바뀌면 안 되는 것 ----------
def test_quotes_urls_code_are_not_touched():
    text = '그는 "구글과 앤트로픽이 이겼다"라고 말했고 “엔비디아도”라고 덧붙였다. 구글은 https://x.com/구글 과 `큐원` 을 썼다.'
    assert fix(text) == ('그는 "구글과 앤트로픽이 이겼다"라고 말했고 “엔비디아도”라고 덧붙였다. Google은 https://x.com/구글 과 `큐원` 을 썼다.')


def test_korean_companies_and_settled_terms_stay():
    text = "삼성전자와 네이버, 카카오, LG가 에이전트 벤치마크에서 토큰, 오픈소스, 프롬프트, 멀티모달을 다뤘다."
    assert fix(text) == text


def test_ordinary_words_overlapping_names_stay():
    text = ("메타데이터와 메타 분석, 커서를 옮기고 판도가 바뀌었다. 크다 라지만 라마단, 구글링, 카본 배출, 러스트 벨트, "
            "파이 차트, 인포그래픽, 테라바이트, 애플리케이션, 할지라도, 솔로 했다.")
    assert fix(text) == text


def test_identifiers_and_source_fields_stay():
    text = "@deepseek-ai/dsh와 v-openrig-build, github.com/deepseek-ai/x를 썼다."
    assert fix(text) == text
    p = page("구글이다.", visual="table", table=Table(title="구글 표", note="", columns=["모델", "회사"], rows=[["큐원3", "구글"], ["젬마4", "구글"]], refs=["it:1#s1"]))
    out = checks.autofix(p, CFG, {}, [], set(), 10, WORDS)[0]
    assert out.sections[0].table.rows == [["Qwen3", "Google"], ["Gemma4", "Google"]] and out.sections[0].table.refs == ["it:1#s1"]


# ---------- 치환 뒤 남은 음차 탐지 ----------
def test_leftover_with_english_in_evidence_becomes_fix_issue():
    p = page("메타가 새 모델을 냈고 파이도 비교했다.")
    issues = term_check.issues(p, pack("Meta released a model. Claude Code, Codex, Hermes, OpenClaw, and Pi."), CFG)
    got = {(i.loc, i.type) for i in issues}
    assert got == {("sections[0].paragraphs[0]", "format")} and len(issues) == 2
    assert "Meta" in issues[0].comment and "Pi" in issues[1].comment


def test_leftover_without_english_is_admin_record_only():
    p = page("메타가 새 모델을 냈다.")
    assert term_check.issues(p, pack("메타가 새 모델을 냈다."), CFG) == []
    recs = term_check.records(p, "메타가 새 모델을 냈다.", CFG)
    assert [(r["origin"], r["type"], r["still_present"]) for r in recs] == [("term", "term_ko", True)]
    from trendsit.brief import check_records as cr
    assert not any(cr.is_public(r) for r in recs)  # 공개 배지가 아니다


def test_leftover_inside_quote_is_not_flagged():
    p = page('그는 "메타가 이겼다"라고 말했다.')
    assert term_check.records(p, "Meta", CFG) == []


# ---------- 지난 발행본 백필(convert) ----------
def test_backfill_convert_counts_dedupes_and_is_idempotent():
    from trendsit.brief.term_backfill import convert
    p = page('토치뉴런(TorchNeuron)과 엔비디아를 비교했다. 그는 "엔비디아가 이겼다"라고 말했다.', title="엔비디아 칩", summary="큐원3.8이 나왔다. 쟁점이다.")
    new, n = convert(p, WORDS)
    assert new.sections[0].paragraphs[0].text == 'TorchNeuron과 NVIDIA를 비교했다. 그는 "엔비디아가 이겼다"라고 말했다.'
    assert new.title == "NVIDIA 칩" and new.summary == "Qwen3.8이 나왔다. 쟁점이다."
    assert n == {"NVIDIA": 2, "TorchNeuron": 1, "Qwen": 1}
    again, n2 = convert(new, WORDS)
    assert again == new and not n2
