"""관리 화면 B단계: 덮어쓰기(토픽 수·순서 기준·알림·관련성 판정 정의 잇기), 순서 기준(rank.py), 행방(fate.py),
일괄 미리보기·토픽 수·순서 기준·알림 API. 네트워크·LLM 없음."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pytest
import yaml

from trendsit.admin import fate
from trendsit.admin.api import AdminApp
from trendsit.admin.api_common import ApiError
from trendsit.brief import rank
from trendsit.brief import select as sel
from trendsit.core import config, overlay
from trendsit.core.db import DB

WEEK = "2026-W48"
RUN = "20261130-070003-weekly-x"


@pytest.fixture
def adir(tmp_path, monkeypatch):
    d = tmp_path / "admin"
    d.mkdir()
    monkeypatch.setenv("TRENDSIT_ADMIN_DIR", str(d))
    overlay.WARNINGS.clear()
    return d


def put(d, name, data):
    (d / name).write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


# ---------- 덮어쓰기: 없으면 지금과 같음 ----------
@pytest.mark.parametrize("name", ["brief.yaml", "ops.yaml", "filter.yaml"])
def test_no_overlay_identical(adir, name):
    assert config.load(name) == config.load(name, overlay=False)


def test_default_rank_is_lexicographic(adir):
    assert config.load("brief.yaml").select.rank.mode == "lexicographic"


def test_topics_max_overlay_and_cap(adir):
    put(adir, "brief.yaml", {"topics_max": 12})
    b = config.load("brief.yaml")
    assert b.select.topics.max == 12 and b.select.topics.min <= 12
    put(adir, "brief.yaml", {"topics_max": 20, "rank": {"mode": "weighted", "weights":
        {"relevance": 1, "sources": 0, "interest": 0, "recency": 0, "priority": 0}}})
    b = config.load("brief.yaml")
    assert b.select.topics.max == min(20, b.select.max_candidates) and b.select.rank.mode == "weighted"


def test_bad_brief_overlay_falls_back(adir):
    put(adir, "brief.yaml", {"topics_max": 99})
    assert config.load("brief.yaml") == config.load("brief.yaml", overlay=False)
    assert any("brief.yaml" in w for w in overlay.WARNINGS)


def test_notify_overlay(adir):
    put(adir, "notify.yaml", {"on_publish": True})
    ops = config.load("ops.yaml")
    assert ops.push.on_publish is True and ops.push.on_nightly_failure == config.load("ops.yaml", overlay=False).push.on_nightly_failure


# ---------- 관련성 판정 정의(relevance_v2.interests) 잇기 ----------
def test_untouched_keywords_keep_relevance_v2(adir):
    put(adir, "keywords.yaml", {"keywords": {"agent": {"note": "메모만"}}})
    a, b = config.load("filter.yaml").relevance_v2, config.load("filter.yaml", overlay=False).relevance_v2
    assert a.interests == b.interests and a.extra_aliases == b.extra_aliases


def test_disabled_keyword_leaves_relevance_v2(adir):
    base = config.load("filter.yaml", overlay=False).relevance_v2
    kid = next(iter(base.extra_aliases))
    put(adir, "keywords.yaml", {"keywords": {kid: {"enabled": False}}})
    v2 = config.load("filter.yaml").relevance_v2
    assert kid not in v2.interests and kid not in v2.extra_aliases


def test_renamed_keyword_gets_new_definition(adir):
    base = config.load("filter.yaml", overlay=False).relevance_v2
    kid = next(k for k in base.interests if k in base.extra_aliases)
    put(adir, "keywords.yaml", {"keywords": {kid: {"name": "완전히 다른 주제"}}})
    v2 = config.load("filter.yaml").relevance_v2
    assert v2.interests[kid].text == overlay.name_only_definition("완전히 다른 주제") and v2.interests[kid].not_ == ""
    assert kid not in v2.extra_aliases  # 옛 이름 기준 보강 별칭도 뺀다


def test_added_keyword_in_relevance_v2(adir):
    put(adir, "keywords.yaml", {"keywords": {"voice-ai": {"name": "음성 AI"}}})
    v2 = config.load("filter.yaml").relevance_v2
    assert v2.interests["voice-ai"].text.startswith("음성 AI")


def test_removed_alias_also_leaves_extra_aliases(adir):
    base = config.load("filter.yaml", overlay=False).relevance_v2
    kid, extra = next((k, v) for k, v in base.extra_aliases.items() if v)
    put(adir, "keywords.yaml", {"keywords": {kid: {"removed_aliases": [extra[0]]}}})
    assert extra[0] not in config.load("filter.yaml").relevance_v2.extra_aliases[kid]


# ---------- 순서 기준 ----------
@dataclass
class M:
    relevance: str
    channel: str = "text"
    source: dict = field(default_factory=dict)


def cands():
    # 점수 동점(3119) 셋: 관심 유사도로 갈린다(지금 규칙)
    return [sel.Candidate(1, "a", ["m1"], {"text": 1}, 3119, [], 9, sim=0.50),
            sel.Candidate(2, "b", ["m2"], {"text": 1}, 3119, [], 9, sim=0.70),
            sel.Candidate(3, "c", ["m3", "m4"], {"text": 2}, 2219, [], 9, sim=0.60),
            sel.Candidate(4, "d", ["m5"], {"text": 1}, 3219, [], 9, sim=0.40)]


MEMBERS = {"m1": M("high", source={"site": "A", "date": "2026-11-29"}), "m2": M("high", source={"site": "A", "date": "2026-11-23"}),
           "m3": M("mid", source={"site": "B", "date": "2026-11-28"}), "m4": M("mid", source={"site": "C", "date": "2026-11-28"}),
           "m5": M("high", source={"site": "D", "date": "2026-11-25"})}


def test_lexicographic_equals_score_key():
    cs = cands()
    feats = rank.features(cs, MEMBERS, date(2026, 11, 29))
    assert [f.cluster_id for f in rank.order(feats, "lexicographic", None)] == [c.cluster_id for c in sorted(cs, key=sel.score_key)]
    cfg = config.load("brief.yaml", overlay=False).select.rank  # 기본(덮어쓰기 없음)
    assert [c.cluster_id for c in sel.top_candidates(cands(), 3, cfg, feats)] == \
        [c.cluster_id for c in sel.top_candidates(cands(), 3)]
    assert all(c.rank_pos == 0 for c in sel.top_candidates(cands(), 3, cfg, feats))


def test_weighted_is_ratio_and_changes_top():
    feats = rank.features(cands(), MEMBERS, date(2026, 11, 29))
    w = {"relevance": 0, "sources": 10, "interest": 0, "recency": 0, "priority": 0}
    w10 = {k: v * 10 for k, v in w.items()}
    assert [f.cluster_id for f in rank.order(feats, "weighted", w)] == [f.cluster_id for f in rank.order(feats, "weighted", w10)]
    assert rank.order(feats, "weighted", w)[0].cluster_id == 3  # 출처가 셋인 묶음이 앞으로


def test_features_values():
    f = {x.cluster_id: x for x in rank.features(cands(), MEMBERS, date(2026, 11, 29), {"B": "high"})}
    assert f[3].sources == pytest.approx(2 / 3) and f[3].priority == 1.0 and f[3].relevance == 0.5
    assert f[1].recency == 1.0 and f[2].recency == pytest.approx(1 / 7, abs=1e-4) and f[2].interest == 1.0


def test_mentions_include_same_url_posts():
    """원문 1 + 같은 원문을 링크한 커뮤니티 글 2 = 언급한 곳 3(지금 규칙의 묶기 점수는 이 값을 쓰지 않는다)."""
    one = [sel.Candidate(1, "a", ["m1"], {"text": 1}, 3119, [], 9, sim=0.5)]
    f0 = rank.features(one, MEMBERS, date(2026, 11, 29))[0]
    f1 = rank.features(one, MEMBERS, date(2026, 11, 29), extra_sites={"m1": ["GeekNews", "Hacker News"]})[0]
    assert f0.sources == pytest.approx(1 / 3) and f1.sources == 1.0 and f1.sites == ["A", "GeekNews", "Hacker News"]
    assert f0.score == f1.score


def test_articles_counts_same_site_and_same_url_posts():
    """다룬 글 수 = 구성원 글 + 같은 원문이라 빠진 글(같은 매체도 셈). log2(n)/log2(8), 8건 이상 1."""
    f = {x.cluster_id: x for x in rank.features(cands(), MEMBERS, date(2026, 11, 29))}
    assert (f[1].n_articles, f[1].articles) == (1, 0.0) and f[3].n_articles == 2 and f[3].articles == pytest.approx(1 / 3, abs=1e-4)
    one = [sel.Candidate(1, "a", ["m1"], {"text": 1}, 3119, [], 9, sim=0.5)]
    g = rank.features(one, MEMBERS, date(2026, 11, 29), extra_sites={"m1": ["A", "A", "GeekNews"]})[0]
    assert g.n_articles == 4 and g.articles == pytest.approx(2 / 3, abs=1e-4) and g.sources == pytest.approx(2 / 3)
    many = rank.features(one, MEMBERS, date(2026, 11, 29), extra_sites={"m1": ["A"] * 20})[0]
    assert many.articles == 1.0 and many.sources == pytest.approx(1 / 3)


def test_weighted_articles_and_old_five_key_weights():
    feats = rank.features(cands(), MEMBERS, date(2026, 11, 29))
    five = {"relevance": 40, "sources": 30, "interest": 10, "recency": 10, "priority": 10}
    assert rank.order(feats, "weighted", five) == rank.order(feats, "weighted", {**five, "articles": 0})
    only = {**dict.fromkeys(five, 0), "articles": 10}
    assert rank.order(feats, "weighted", only)[0].cluster_id == 3  # 글이 둘인 묶음이 앞으로


def test_old_five_key_overlay_and_features_file(adir, tmp_path):
    put(adir, "brief.yaml", {"rank": {"mode": "weighted", "weights":
                                      {"relevance": 10, "sources": 50, "interest": 15, "recency": 10, "priority": 15}}})
    assert config.load("brief.yaml").select.rank.weights.articles == 0
    raw = {"week": WEEK, "clusters": [{k: v for k, v in vars(f).items() if k not in ("articles", "n_articles")}
                                      for f in rank.features(cands(), MEMBERS, date(2026, 11, 29))]}
    (tmp_path / f"{WEEK}.json").write_text(json.dumps(raw), encoding="utf-8")
    back, _ = rank.load(WEEK, tmp_path)
    assert all(f.articles == 0.0 for f in back)


def test_same_as_sites_query(tmp_path):
    db = DB(tmp_path / "t.db")
    with db.conn:
        db.conn.execute("INSERT INTO sources(id, channel, name) VALUES ('openai','text','OpenAI'),('geeknews','text','GeekNews')")
        for iid, src in ((1, "openai"), (2, "geeknews")):
            db.conn.execute("INSERT INTO items(id, source_id, channel, external_id, week) VALUES (?,?,'text',?,?)", (iid, src, f"e{iid}", WEEK))
        db.conn.execute("INSERT INTO item_same_as(item_id, canonical_id, reason) VALUES (1,1,'x'),(2,1,'same_url:x')")
    assert rank.same_as_sites(db.conn, WEEK) == {"it:1": ["GeekNews"]}


def test_features_file_roundtrip(tmp_path):
    feats = rank.features(cands(), MEMBERS, date(2026, 11, 29))
    rank.save(WEEK, feats, {"limit": 20}, tmp_path)
    back, meta = rank.load(WEEK, tmp_path)
    assert back == feats and meta["limit"] == 20


# ---------- 한 주 가짜 DB ----------
def make_week_db(path: Path) -> None:
    db = DB(path)
    with db.conn:
        db.conn.execute("INSERT INTO weeks VALUES (?, '2026-11-23', '2026-11-29', 'published', ?, '2026-11-30T07:20:00+09:00')",
                        (WEEK, RUN))
        db.conn.execute("INSERT INTO runs(id, kind, started_at, status, week, summary_json) VALUES (?, 'weekly', "
                        "'2026-11-30T07:00:00+09:00', 'ok', ?, ?)", (RUN, WEEK, json.dumps({"cluster_run": RUN})))
        db.conn.execute("INSERT INTO sources(id, channel, name) VALUES ('simonw','text','Simon'),('aitimes','text','AI타임스')")
        rows = [  # id, source, title, summary, status, reason, created_at
            (1, "simonw", "MCP server for datasette", "", "pass", None, "2026-11-28T03:00:00+09:00"),
            (2, "simonw", "Agents in production", "", "pass", None, "2026-11-28T03:00:00+09:00"),
            (3, "aitimes", "태양광 발전소 인수 소식", "", "filtered", "excluded:인수", "2026-11-28T03:00:00+09:00"),
            (4, "aitimes", "날씨 소식", "", "filtered", "no_keyword", "2026-11-28T03:00:00+09:00"),
            (5, "aitimes", "에이전트 관련 늦은 글", "", "pass", None, "2026-11-30T09:00:00+09:00"),
            (6, "simonw", "Low relevance agent", "", "pass", None, "2026-11-28T03:00:00+09:00"),
        ]
        for iid, src, title, summ, st, why, created in rows:
            db.conn.execute("INSERT INTO items(id, source_id, channel, external_id, title, day, week, filter_status, filter_reason, "
                            "summary_feed, created_at) VALUES (?,?,'text',?,?,'2026-11-28',?,?,?,?,?)",
                            (iid, src, f"e{iid}", title, WEEK, st, why, summ, created))
        db.conn.execute("INSERT INTO item_relevance(item_id, model, score, decision, reason) "
                        "VALUES (6, 'm', 0.2, 'drop', 'judge_drop:비AI개발')")
        db.conn.execute("INSERT INTO item_keywords VALUES (1,'mcp-tools','title'),(2,'agent','title')")
        for cid, member, score in ((10, "it:1", 3119), (11, "it:2", 3119)):
            db.conn.execute("INSERT INTO clusters(id, run_id, week, label, channels_json, n_items, score, body_json) "
                            "VALUES (?,?,?,?,'{}',1,?,'{}')", (cid, RUN, WEEK, f"c{cid}", score))
            db.conn.execute("INSERT INTO cluster_items VALUES (?,?,'text','seed',NULL)", (cid, member))
        db.conn.execute("INSERT INTO topics(run_id, topic_id, week, cluster_ids_json, rank, lead, status, title) "
                        "VALUES (?, 't1', ?, '[10]', 1, 1, 'passed', 'MCP 토픽')", (RUN, WEEK))
        db.conn.execute("INSERT INTO briefing_plans(run_id, week, source, plan_json) VALUES (?,?,'model',?)",
                        (RUN, WEEK, json.dumps({"decisions": [{"cluster_id": 10}, {"cluster_id": 11}]})))
    db.close()


@pytest.fixture
def app(adir, tmp_path):
    dbp = tmp_path / "trendsit.db"
    make_week_db(dbp)
    sj = tmp_path / "site.json"
    sj.write_text(json.dumps({"runs": [{"id": RUN, "kind": "weekly", "status": "ok", "label": "from cluster", "week": "2026-w48",
                                        "at": "2026-11-30T07:00:00+09:00", "duration_sec": 1200, "cost_usd": 0.2,
                                        "summary": {"topics": 10}}]}), encoding="utf-8")
    return AdminApp(adir, db_path=dbp, site_json=sj, push_dir=tmp_path / "push")


def test_fate_of_each_item(app):
    with app._db() as db:
        ctx = fate.week_ctx(db, fate.latest_week(db))
        f = {o["id"]: o for o in fate.items(db, ctx)}
    assert f[1]["f"] == "pub" and f[1]["p"] == 1
    assert f[2]["f"] == "cand"
    assert f[3]["f"] == "ex" and f[3]["w"] == "인수"
    assert f[4]["f"] == "kw" and f[5]["f"] == "late" and f[6]["f"] == "rel"
    assert f[6]["rw"] == "비AI 개발 글" and "rw" not in f[1]


def test_rel_reason_korean_without_code():
    assert fate.rel_reason("below_gate") == "유사도 기준 미달"
    assert fate.rel_reason("judge_drop:투자·주가·실적") == "투자·주가·실적"
    assert fate.rel_reason(None) is None and fate.rel_reason("") is None and fate.rel_reason("judge_keep") is None


def test_week_view_and_sources_week(app):
    w = app.week_view()
    assert w["week"]["id"] == WEEK and w["funnel"]["collected"] == 6 and w["funnel"]["fate"]["pub"] == 1
    sw = app.source_week()["by"]
    assert sw["aitimes"] == {"n": 2, "late": 1, "pass": 0}


def test_batch_preview_disable_and_exclude(app):
    p = app.keyword_batch_preview({})
    assert p["gain"] == 0 and p["lose"] == 0
    p = app.keyword_batch_preview({"keywords": {"mcp-tools": False}})
    assert 1 in [x["id"] for x in p["examples"] if not x["gain"]] and p["lose_reached_editor"] >= 1
    p = app.keyword_batch_preview({"exclude_remove": ["인수"], "add": ["태양광"]})
    assert 3 in [x["id"] for x in p["examples"] if x["gain"]]
    assert app.store.history() == []  # 미리보기는 아무것도 쓰지 않는다


def test_keyword_only_equals_preview_lose(app):
    """기준 설정의 "단독 일치 n건"(= 확인 시트 "이 키워드만 일치 n건 제외")과 그 키워드를 끈 미리보기 "−n건"이 같은 계산(12/2 UX 재확인 A3:
    통계는 저장된 일치 기록, 미리보기는 지금 규칙으로 다시 계산해 67 · 68처럼 어긋났다)."""
    stats = {k["id"]: k["only"] for k in app.keyword_stats()["keywords"]}
    _, _, effs = app._keywords()
    on = [e.id for e in effs if e.enabled]
    assert on and any(stats[k] for k in on)
    for kid in on:
        assert stats[kid] == app.keyword_batch_preview({"keywords": {kid: False}})["lose"], kid


def test_preview_cut_is_next_setting(app):
    """앞으로를 미리 보는 곳의 "상위 N" = 설정 max_candidates, 지난주 사실은 그 주 값(12/2 UX 재확인 A1)."""
    cut = config.load("brief.yaml", overlay=False).select.max_candidates
    assert app.week_items()["cut"] == cut and app.keyword_batch_preview({})["cut"] == cut
    feats = [rank.Features(10, "c10", 3119, 0.5, 1, 1 / 3, 0.25, 1, 0.5, ["Simon"], "2026-11-28", {"text": 1}),
             rank.Features(11, "c11", 3119, 0.4, 1, 1 / 3, 0, 1, 0.5, ["AI타임스"], "2026-11-28", {"text": 1})]
    rank.save(WEEK, feats, {"limit": 20}, app.store.dir / "rank_features")
    v = app.rank_view()
    assert v["limit"] == cut and v["week_limit"] == 20
    assert app.rank_preview({"weights": {"relevance": 10, "sources": 0, "interest": 0, "recency": 0, "priority": 0}})["limit"] == cut


def test_topic_estimate_scales_with_candidates(app):
    """예상 시간·비용 재료: 주간 실행을 고정 · 후보 수에 비례 · 토픽 수에 비례로 나눔(12/2 UX 재확인 A4)."""
    sj = json.loads(app.site_json.read_text(encoding="utf-8"))
    sj["runs"][0]["steps"] = [{"name": "cluster + decide", "duration_sec": 100, "cost_usd": 0.02},
                              {"name": "editor_select", "duration_sec": 60, "cost_usd": 0.008},
                              {"name": "writer ⇄ critic", "duration_sec": 1000, "cost_usd": 0.17},
                              {"name": "weekly 끝", "duration_sec": 1160, "cost_usd": 0.198}]
    app.site_json.write_text(json.dumps(sj), encoding="utf-8")
    m = app.topics_view()["model"]
    assert m == [{"cands": 2, "fixed_sec": 100, "fixed_usd": 0.02, "cand_sec": 30, "cand_usd": 0.004,
                  "topic_sec": 100, "topic_usd": pytest.approx(0.017)}]


def test_batch_preview_rejects_unknown(app):
    with pytest.raises(ApiError):
        app.keyword_batch_preview({"keywords": {"nope": False}})
    with pytest.raises(ApiError):
        app.keyword_batch_preview({"other": 1})


def test_topics_put_and_pending(app):
    v = app.topics_view()
    assert v["max"] == config.load("brief.yaml", overlay=False).select.topics.max and v["per_topic"]["min"][0] == pytest.approx(2.0)
    app.topics_put({"max": 12})
    assert config.load("brief.yaml").select.topics.max == 12
    assert any(p["file"] == "brief.yaml" and p["when"] == "week" for p in app.pending())
    with pytest.raises(ApiError):
        app.topics_put({"max": 3})
    app.topics_put({"max": v["base_max"]})  # 기본값으로 돌리면 칸을 지운다
    assert overlay.read_user_brief(app.store.dir).topics_max is None


def test_rank_put_keeps_user_values(app):
    w = {"relevance": 30, "sources": 30, "interest": 10, "recency": 5, "priority": 0}
    app.rank_put({"mode": "weighted", "weights": w})
    six = {**w, "articles": 0}  # 예전 다섯 기준 요청: 다룬 글 수는 0
    assert app.rank_view()["weights"] == six and app.rank_view()["mode"] == "weighted"
    assert config.load("brief.yaml").select.rank.weights.model_dump() == six
    app.rank_put({"mode": "weighted", "weights": {**w, "articles": 40}})
    assert app.rank_view()["weights"] == {**w, "articles": 40}  # 다른 항목은 그대로
    with pytest.raises(ApiError):
        app.rank_put({"mode": "weighted", "weights": {**w, "relevance": 0, "sources": 0, "interest": 0, "recency": 0}})


def test_notify_requires_device(app):
    with pytest.raises(ApiError) as e:
        app.notify_put({"on_publish": True})
    assert e.value.status == 409
    app.notify_put({"on_publish": False})
    assert config.load("ops.yaml").push.on_publish is False


def test_source_priority_reflected_in_rank_preview(app):
    """소스 화면에서 우선순위를 바꾸면 다음 발행 전에도 정렬 미리보기 재료에 반영(사용자 의도: 영상 소스 우선)."""
    feats = [rank.Features(10, "c10", 3119, 0.5, 1, 1 / 3, 0.25, 1, 0.5, ["Simon"], "2026-11-28", {"text": 1}),
             rank.Features(11, "c11", 3119, 0.4, 1, 1 / 3, 0, 1, 0.5, ["AI타임스"], "2026-11-28", {"text": 1})]
    rank.save(WEEK, feats, {"limit": 20}, app.store.dir / "rank_features")
    before = {c["id"]: c["f"]["priority"] for c in app.rank_view()["clusters"]}
    app.patch_source("simonw", {"priority": "high"})
    after = {c["id"]: c["f"]["priority"] for c in app.rank_view()["clusters"]}
    assert before == {10: 0.5, 11: 0.5} and after == {10: 1.0, 11: 0.5}
    w = {"relevance": 0, "sources": 0, "interest": 0, "recency": 0, "priority": 10}
    assert app.rank_preview({"weights": w})["order"][0] == 10


def test_pending_is_net_diff_with_item_revert(app):
    """적용 대기 = 마지막 실행 때 설정과의 항목 단위 차이(12/2 리뷰). 문구는 무엇 · 어떻게, 영문 id·이력 번호 없음.
    한 항목만 되돌리면 같은 파일의 다른 변경은 남고, 상쇄된 변경과 되돌림은 목록에 나오지 않는다."""
    import re as _re

    src = config.load("sources.yaml", overlay=False)
    simon = next(s.name for s in src.text if s.id == "simonw")
    agent = next(k.canonical for k in config.load("keywords.yaml", overlay=False).keywords if k.id == "agent")
    app.update_keyword("agent", {"enabled": False})
    app.add_keyword({"name": "음성 AI"})
    app.set_exclude({"add": ["부동산"], "remove": []})
    app.patch_source("simonw", {"priority": "high"})
    app.patch_source("simonw", {"enabled": False})
    app.patch_source("simonw", {"enabled": True})  # 상쇄 → 목록에 없음
    app.rank_put({"mode": "weighted", "weights": {"relevance": 10, "sources": 50, "interest": 15, "recency": 10, "priority": 15}})
    app.topics_put({"max": 12})
    got = {p["key"]: (p["label"], p["when"]) for p in app.pending()}
    assert got == {
        "kw:agent": (f"키워드 '{agent}' · 사용 안 함", "night"), "kw:ai": ("키워드 '음성 AI' · 추가", "night"),
        "ex:부동산": ("제외어 '부동산' · 추가", "night"), "priority:simonw": (f"소스 '{simon}' · 우선순위 높음", "week"),
        "topics_max": ("토픽 수 · 12개", "week"),
        "rank": ("정렬 기준 · 직접 설정 관련성 10 · 언급한 곳 수 50 · 다룬 글 수 0 · 관심사 유사도 15 · 최신성 10 · 소스 우선순위 15", "week")}
    for label, _ in got.values():
        assert not _re.search(r"\d{8}T\d{6}|simonw|\.yaml", label), label
    app.pending_revert({"file": "keywords.yaml", "key": "kw:agent"})  # 이것만 되돌림
    keys = {p["key"] for p in app.pending()}
    assert "kw:agent" not in keys and {"kw:ai", "ex:부동산"} <= keys
    assert "agent" in {k.id for k in config.load("keywords.yaml").keywords}
    app.pending_revert({"file": "keywords.yaml", "key": "ex:부동산"})
    assert "부동산" not in config.load("keywords.yaml").exclude and "kw:ai" in {p["key"] for p in app.pending()}
    with pytest.raises(ApiError):
        app.pending_revert({"file": "keywords.yaml", "key": "kw:없음"})


def _js_rank(v):
    """rank.js rank(): 저장 가중치면 Σw·f/Σw 내림차순(동점은 now), 아니면 now 순."""
    w = v["weights"] if v["mode"] == "weighted" else None
    cl = v["clusters"]
    if w:
        t = sum(w.values())
        cl = sorted(cl, key=lambda c: (-round(sum(w[k] * c["f"][k] for k in rank.KEYS) / t, 9), c["now"]))
    return {c["id"]: i for i, c in enumerate(cl, 1)}


def test_now_rank_same_everywhere(app):
    """글 찾기 "정렬 N위"(week_items n)·조정 제안(rank.js)·정렬 미리보기 now가 같은 "지금 순위" = 지금 저장된 정렬 규칙(12/4)."""
    feats = [rank.Features(10, "c10", 3119, 0.5, 1, 1 / 3, 0.25, 1, 0.5, ["Simon"], "2026-11-28", {"text": 1}),
             rank.Features(11, "c11", 3119, 0.4, 1, 1 / 3, 0, 1, 0.5, ["AI타임스"], "2026-11-28", {"text": 1})]
    rank.save(WEEK, feats, {"limit": 20}, app.store.dir / "rank_features")
    item_cluster = {1: 10, 2: 11}
    probe = {"relevance": 0, "sources": 0, "interest": 0, "recency": 0, "priority": 10}

    def check(expect):
        find = {item_cluster[o["id"]]: o["n"] for o in app.week_items()["items"] if o["id"] in item_cluster}
        pv_now = {m["id"]: m["now"] for m in app.rank_preview({"weights": probe})["moved"]}
        assert find == expect and _js_rank(app.rank_view()) == expect
        assert all(expect[c] == n for c, n in pv_now.items())

    check({10: 1, 11: 2})  # 저장 규칙 없음 = 기본 정렬
    app.patch_source("aitimes", {"priority": "high"})
    app.rank_put({"mode": "weighted", "weights": probe})
    check({11: 1, 10: 2})  # 저장된 가중치(소스 우선순위 반영)
    app.rank_put({"mode": "lexicographic"})
    check({10: 1, 11: 2})
