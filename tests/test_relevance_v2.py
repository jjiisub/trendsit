"""기획 121 R: 관련성 판정 고도화(filter.yaml relevance_v2). 기본값은 꺼짐 = 지금 동작. LLM은 모의 전송, 임베더는 해시."""

import json

import pytest

from tests.conftest import FakeTransport, make_ctx, response
from trendsit.core import config
from trendsit.core.config import FilterConfig, KeywordsConfig
from trendsit.filter import relevance_v2 as rv2
from trendsit.filter.embed import HashEmbedder, run_filter
from trendsit.filter.rerank import MockReranker

KW = KeywordsConfig.model_validate({"keywords": [
    {"id": "agent", "canonical": "AI 에이전트", "aliases": ["agent", "에이전트"]},
    {"id": "ai-general", "canonical": "AI 일반", "aliases": ["AI", "인공지능"]},
    {"id": "frontier-release", "canonical": "프런티어 모델", "aliases": ["Claude", "Gemini"]},
], "exclude": ["주가"]})
TAIL = ["Powered by AItimes AI Solution", r"AI타임스\s+\S+@aitimes\.com.*"]


def cfg(**v2) -> FilterConfig:
    return FilterConfig.model_validate({
        "model": "mock", "instruction": "판단", "drop_below": 0.3, "rescue_above": 0.5,
        "interests": [{"keyword_id": "agent", "text": "AI 에이전트 도구 호출 계획 실행 agent tool"},
                      {"keyword_id": "ai-general", "text": "인공지능 언어 모델 생성형 AI 서비스 새 기능"},
                      {"keyword_id": "frontier-release", "text": "프런티어 모델 새 버전 출시 Claude Gemini"}],
        "relevance_v2": v2})


def add(db, iid, title, body, *, status="pass", reason=None, source="aitimes", day="2026-11-02"):
    db.conn.execute(
        "INSERT INTO items(id, source_id, channel, kind, external_id, url, title, day, week, summary_feed, "
        "filter_status, filter_reason, score, published_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (iid, source, "text", "x", f"e{iid}", f"https://x/{iid}", title, day, "2026-W45", None, status, reason, 0,
         f"{day}T09:00:00+09:00"))
    db.conn.execute("INSERT INTO item_texts(item_id, text) VALUES (?, ?)", (iid, body))
    db.conn.commit()


def decisions(db):
    return {r[0]: (r[1], r[2]) for r in db.conn.execute("SELECT item_id, decision, reason FROM item_relevance")}


def test_repo_config_is_on_since_1201():
    """2026-12-01 실서비스에서 켬(dev·test P 0.89·R 0.95). 되돌리려면 filter.yaml의 enabled·judge·rank_from_judge를 false로."""
    v2 = config.load("filter.yaml").relevance_v2
    assert v2.enabled is True and v2.judge is True and v2.rank_from_judge is True and v2.gate_above == 0.40
    assert config.load("ops.yaml").filter_lookback_days == 1
    assert set(v2.interests) == {k.id for k in config.load("keywords.yaml").keywords}  # 판정용 정의가 키워드 13개와 같다
    rv2.keywords_with_aliases(config.load("keywords.yaml"), v2.extra_aliases)  # 보강 별칭의 키워드 id가 모두 있다


def test_strip_and_aliases():
    body = "광주 백화점 판매가 늘었다.\n신우준 기자 society@aitimes.com\nPowered by AItimes AI Solution"
    assert "AI" not in rv2.strip_boilerplate(body, TAIL).replace("aitimes", "")
    kw = rv2.keywords_with_aliases(KW, {"frontier-release": ["클로드"], "agent": ["agent"]})
    assert kw.keywords[2].aliases == ["Claude", "Gemini", "클로드"] and kw.keywords[0].aliases == ["agent", "에이전트"]
    assert KW.keywords[2].aliases == ["Claude", "Gemini"]  # 원본은 그대로
    with pytest.raises(ValueError, match="없는 키워드"):
        rv2.keywords_with_aliases(KW, {"nope": ["x"]})
    # 관리 화면에서 끈 기본 키워드(kw에 없음)의 보강 별칭은 건너뛴다. 기본에도 없는 id는 여전히 오류
    kw = rv2.keywords_with_aliases(KW, {"multimodal": ["이미지 생성"], "agent": ["에이전틱"]}, off=["multimodal"])
    assert [k.id for k in kw.keywords] == ["agent", "ai-general", "frontier-release"]
    assert kw.keywords[0].aliases == ["agent", "에이전트", "에이전틱"]
    with pytest.raises(ValueError, match="없는 키워드"):
        rv2.keywords_with_aliases(KW, {"nope": ["x"]}, off=["multimodal"])


@pytest.mark.parametrize("status, reason, score, excl, expect", [
    ("pass", None, 0.35, False, ("keep", "keyword_pass")),
    ("filtered", "excluded:주가", 0.9, False, ("drop", "excluded:주가")),
    ("filtered", "excluded:주가", 0.9, True, ("keep", "rescued_excluded")),
    ("filtered", "excluded:주가", 0.4, True, ("drop", "excluded:주가")),
    ("filtered", "no_keyword", 0.6, True, ("keep", "rescued")),
])
def test_decide(status, reason, score, excl, expect):
    assert rv2.decide(status, reason, score, 0.3, 0.5, excl) == expect


def test_disabled_keeps_current_behavior(ctx):
    db = ctx.db
    add(db, 1, "광주 백화점 판매 4.6% 증가", "판매가 늘었다.\nPowered by AItimes AI Solution")  # 꼬리 AI로 통과한 글
    run_filter(db, cfg(), HashEmbedder(), "r0", keywords=KW)  # 기본값(꺼짐)
    assert decisions(db)[1][1] in ("keyword_pass", "low_similarity")  # 저장된 키워드 판정(pass) 그대로


def test_enabled_rules_without_judge(ctx):
    db = ctx.db
    add(db, 1, "광주 백화점 판매 4.6% 증가", "판매가 늘었다.\nPowered by AItimes AI Solution")
    add(db, 2, "클로드 새 버전 출시", "앤트로픽이 클로드 새 버전을 공개했다", status="filtered", reason="no_keyword")
    c = cfg(enabled=True, strip_patterns=TAIL, extra_aliases={"frontier-release": ["클로드"]})
    run_filter(db, c, HashEmbedder(), "r1", keywords=KW)
    got = decisions(db)
    assert got[1] == ("drop", "no_keyword")  # 꼬리 문구를 지우면 키워드가 없다
    assert got[2][1] in ("keyword_pass", "low_similarity")  # 보강 별칭 '클로드'로 그물 통과
    assert db.conn.execute("SELECT filter_status FROM items WHERE id=2").fetchone()[0] == "filtered"  # 저장값은 그대로


def verdict(label, kws=(), types=()):
    return response(json.dumps({"reason": "2: 판정", "label": label, "keyword_ids": list(kws), "drop_types": list(types),
                                "unsure": False, "log": f"{label}", "attention": False}, ensure_ascii=False))


@pytest.fixture
def ctx(tmp_path):
    return make_ctx(tmp_path, FakeTransport([]), spec_cap=1.0)


def test_judge_gate_calls_reuse_and_stop(ctx):
    db = ctx.db
    add(db, 1, "AI 에이전트 프레임워크 설계", "에이전트가 도구를 호출한다")  # 그물 통과 → LLM keep
    add(db, 2, "에이전트 도입 고객 사례", "에이전트로 비용을 줄였다")  # 그물 통과 → LLM drop
    add(db, 3, "지역 축제 안내", "축제가 열린다", status="filtered", reason="no_keyword")  # 그물 밖, 점수 낮음 → LLM 안 부름
    ctx.llm.transport.responses += [verdict("keep", ["agent"]), verdict("drop", types=["홍보·고객사례"])]
    c = cfg(enabled=True, judge=True, gate_above=0.9)
    res = run_filter(db, c, HashEmbedder(), "r1", keywords=KW, ctx=ctx)
    got = decisions(db)
    assert got[1] == ("keep", "judge_keep") and got[2] == ("drop", "judge_drop:홍보·고객사례")
    assert got[3] == ("drop", "below_gate")
    assert res.judge["called"] == 2 and res.judge["gated_out"] == 1 and ctx.llm.transport.calls == 2
    body = ctx.llm.transport.bodies[0]["messages"][1]["content"]
    assert "keywords[1].definition" in body and "<document id=\"it:1\"" in body
    again = run_filter(db, c, HashEmbedder(), "r2", keywords=KW, ctx=ctx)  # 같은 글은 다시 묻지 않는다
    assert again.judge["reused"] == 2 and ctx.llm.transport.calls == 2 and decisions(db)[1] == ("keep", "judge_keep")


def test_judge_failure_keeps_item(ctx):
    db = ctx.db
    add(db, 1, "AI 에이전트 프레임워크 설계", "에이전트가 도구를 호출한다")
    ctx.llm.transport.responses += [response("not json")] * 3  # 스키마 실패 3회 → 대체 출력(keep)
    res = run_filter(db, cfg(enabled=True, judge=True), HashEmbedder(), "r1", keywords=KW, ctx=ctx)
    assert decisions(db)[1] == ("keep", "judge_failed") and res.judge["failed"] == 1
    ctx.llm.transport.responses += [verdict("drop", types=["언급만"])]  # 실패한 글은 다음 실행에서 다시 판정
    again = run_filter(db, cfg(enabled=True, judge=True), HashEmbedder(), "r2", keywords=KW, ctx=ctx)
    assert decisions(db)[1] == ("drop", "judge_drop:언급만") and again.judge["called"] == 1


def test_judge_needs_ctx(ctx):
    add(ctx.db, 1, "AI 에이전트", "에이전트")
    with pytest.raises(RuntimeError, match="ctx"):
        run_filter(ctx.db, cfg(enabled=True, judge=True), HashEmbedder(), "r1", keywords=KW)


def test_bm25_relative_and_mock_reranker():
    docs = ["RAG 검색 임베딩 벡터", "축제 안내", "임베딩 리랭커 RAG"]
    s = rv2.bm25_relative(docs, ["d1", "d1", "d1"], ["RAG 임베딩 검색"])
    assert max(s) == 1.0 and s[1] == 0.0
    r = MockReranker().score([("RAG 임베딩", "RAG 임베딩 검색"), ("RAG 임베딩", "축제")])
    assert r[0] > 0.5 > r[1]


def test_bench_ledger_weighted_policy(tmp_path):
    from eval.relevance_bench import Ledger

    p = tmp_path / "spend.json"
    p.write_text(json.dumps({"main_usd": 3.0, "temp_usd": 0.0, "by_lane": {}, "policy": {
        "mode": "weighted", "weights": {"main": 1, "temp": 4}, "caps": {"main": 5.0, "temp": 8.0},
        "since": {"main_usd": 3.0, "temp_usd": 0.0}}}))
    led = Ledger(p)
    assert led.key_env() == "OPENROUTER_API_KEY_TEMP"  # 둘 다 0 → 가중치 큰 임시 키 먼저
    led.add("OPENROUTER_API_KEY_TEMP", 0.4)  # temp 0.4/4 = 0.1 > main 0/1
    assert led.key_env() == "OPENROUTER_API_KEY"
    led.add("OPENROUTER_API_KEY", 0.05)  # main 0.05 < temp 0.1
    assert led.key_env() == "OPENROUTER_API_KEY"
    d = json.loads(p.read_text())
    assert d["by_lane"]["relevance"] == {"temp_usd": 0.4, "main_usd": 0.05}
    d["main_usd"], d["temp_usd"] = 5.0, 8.0
    p.write_text(json.dumps(d))
    with pytest.raises(RuntimeError, match="상한"):
        led.key_env()
    del d["policy"]
    d["main_usd"] = 1.0
    p.write_text(json.dumps(d))
    assert led.key_env() == "OPENROUTER_API_KEY"  # policy 없으면 주 키 먼저


def test_bench_local_window():
    from datetime import datetime

    from eval.relevance_bench import KST, in_window

    def at(h, m):
        return datetime(2026, 12, 1, h, m, tzinfo=KST)

    assert in_window(at(0, 0)) and in_window(at(1, 39)) and in_window(at(2, 50)) and in_window(at(6, 59))
    assert not in_window(at(1, 40)) and not in_window(at(2, 0)) and not in_window(at(7, 0)) and not in_window(at(16, 0))


def test_rank_from_judge_sets_member_relevance(tmp_path, monkeypatch):
    """후속 2(a): 판정 keep 글은 묶음 점수의 관련성 등급 high. 기본(꺼짐)은 카드 relevance 그대로."""
    from trendsit.brief.evidence import text_members
    from trendsit.core.db import DB

    db = DB(tmp_path / "t.db")
    db.conn.execute("INSERT INTO sources(id, channel, name) VALUES ('openai','text','OpenAI')")
    card = json.dumps({"quotes": [{"n": 1, "text": "문장"}], "summary": "요약이다.", "relevance": "mid",
                       "entities": [], "keywords": ["agent"]})
    for i, reason in ((1, "judge_keep"), (2, "keyword_pass")):
        db.conn.execute("INSERT INTO items(id, source_id, channel, external_id, title, url, day, week) "
                        "VALUES (?,?,?,?,?,?,?,?)", (i, "openai", "text", f"e{i}", f"t{i}", f"https://x/{i}",
                                                      "2026-11-02", "2026-W45"))
        db.conn.execute("INSERT INTO item_cards(item_id, version, card_json) VALUES (?, 1, ?)", (i, card))
        db.conn.execute("INSERT INTO item_relevance(item_id, model, score, decision, reason) VALUES (?,?,?,?,?)",
                        (i, "m", 0.5, "keep", reason))
    db.conn.commit()
    real = config.load

    def loader(on):
        def load(name, *a, **k):
            c = real(name, *a, **k)
            if name == "filter.yaml":
                v2 = c.relevance_v2.model_copy(update={"enabled": on, "judge": on, "rank_from_judge": on})
                c = c.model_copy(update={"relevance_v2": v2})
            return c
        return load

    monkeypatch.setattr(config, "load", loader(False))
    assert {m.key: m.relevance for m in text_members(db, "2026-W45")[0]} == {"it:1": "mid", "it:2": "mid"}
    monkeypatch.setattr(config, "load", loader(True))
    assert {m.key: m.relevance for m in text_members(db, "2026-W45")[0]} == {"it:1": "high", "it:2": "mid"}
