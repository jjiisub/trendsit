"""관리 화면 덮어쓰기(core/overlay.py): config.load 병합 규칙, 잘못된 파일이면 기본값 + 경고, 확장 인터페이스, nightly 기록."""

from __future__ import annotations

import os
from datetime import date

import pytest
import yaml
from pydantic import ValidationError

from trendsit.collect.keywords import KeywordMatcher
from trendsit.core import config, overlay


@pytest.fixture
def adir(tmp_path, monkeypatch):
    d = tmp_path / "admin"
    d.mkdir()
    monkeypatch.setenv("TRENDSIT_ADMIN_DIR", str(d))
    overlay.WARNINGS.clear()
    return d


def put(d, name, data):
    (d / name).write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def base(name):
    return config.load(name, overlay=False)


# ---------- 없으면 지금과 같음 ----------
@pytest.mark.parametrize("name", ["keywords.yaml", "filter.yaml", "sources.yaml"])
def test_no_overlay_is_identical(adir, name):
    assert config.load(name) == base(name)


@pytest.mark.parametrize("name", ["keywords.yaml", "filter.yaml", "sources.yaml"])
def test_empty_overlay_files_are_identical(adir, name):
    put(adir, "keywords.yaml", {"keywords": {}})
    put(adir, "sources.yaml", {})
    assert config.load(name) == base(name)
    assert overlay.WARNINGS == []


def test_config_dir_skips_overlay(adir):
    put(adir, "keywords.yaml", {"keywords": {"agent": {"enabled": False}}})
    assert "agent" in {k.id for k in config.load("keywords.yaml", config.ROOT / "config").keywords}
    assert "agent" not in {k.id for k in config.load("keywords.yaml").keywords}


def test_env_switch_disables_overlay(adir, monkeypatch):
    put(adir, "keywords.yaml", {"keywords": {"agent": {"enabled": False}}})
    monkeypatch.setenv("TRENDSIT_ADMIN_OVERLAY", "0")
    assert config.load("keywords.yaml") == base("keywords.yaml")


# ---------- 키워드 ----------
def test_disable_keyword_removes_from_keywords_and_interests(adir):
    put(adir, "keywords.yaml", {"keywords": {"eval": {"enabled": False}}})
    kw, flt = config.load("keywords.yaml"), config.load("filter.yaml")
    assert "eval" not in {k.id for k in kw.keywords}
    assert "eval" not in {i.keyword_id for i in flt.interests}
    assert len(kw.keywords) == len(base("keywords.yaml").keywords) - 1


def test_added_keyword_pending_works_with_name_only(adir):
    put(adir, "keywords.yaml", {"keywords": {"hugging-face": {"name": "Hugging Face", "note": "허브 소식"}}})
    kw, flt = config.load("keywords.yaml"), config.load("filter.yaml")
    k = next(k for k in kw.keywords if k.id == "hugging-face")
    assert k.canonical == "Hugging Face" and k.aliases == ["Hugging Face"]  # pending: 별칭 = 이름 하나
    i = next(i for i in flt.interests if i.keyword_id == "hugging-face")
    assert i.text == overlay.name_only_definition("Hugging Face", "허브 소식")
    m = KeywordMatcher(kw).match("Hugging Face releases a new hub feature")
    assert m.filter_status == "pass" and m.keywords["hugging-face"] == "title"
    assert config.check_all() == []  # 기본 파일 검증은 그대로


def test_managed_auto_replaces_aliases_and_definition(adir):
    put(adir, "keywords.yaml", {"keywords": {"hf": {"name": "Hugging Face"}}})
    overlay.write_managed("hf", overlay.ManagedKeyword(for_name="Hugging Face", definition="Hugging Face 허브와 라이브러리 소식",
                                                       aliases=["Hugging Face", "HF Hub", "transformers"],
                                                       generated_at="2026-12-01T00:00:00+00:00"))
    k = next(k for k in config.load("keywords.yaml").keywords if k.id == "hf")
    assert k.aliases == ["Hugging Face", "HF Hub", "transformers"]
    assert next(i for i in config.load("filter.yaml").interests if i.keyword_id == "hf").text.startswith("Hugging Face 허브")
    # 이름을 바꾸면 만든 이름과 달라서 pending으로(별칭 = 새 이름)
    put(adir, "keywords.yaml", {"keywords": {"hf": {"name": "HF"}}})
    assert next(k for k in config.load("keywords.yaml").keywords if k.id == "hf").aliases == ["HF"]


def test_default_keyword_rename_goes_pending_and_keeps_order(adir):
    put(adir, "keywords.yaml", {"keywords": {"rag-search": {"name": "검색 증강"}}})
    kw = config.load("keywords.yaml")
    assert [k.id for k in kw.keywords] == [k.id for k in base("keywords.yaml").keywords]
    k = next(k for k in kw.keywords if k.id == "rag-search")
    assert k.aliases == ["검색 증강"]


def test_removed_alias_and_zero_aliases(adir):
    agent = next(k for k in base("keywords.yaml").keywords if k.id == "agent")
    put(adir, "keywords.yaml", {"keywords": {"agent": {"removed_aliases": ["AGENT"]}}})  # 대소문자 무시
    assert "agent" not in next(k for k in config.load("keywords.yaml").keywords if k.id == "agent").aliases
    put(adir, "keywords.yaml", {"keywords": {"agent": {"removed_aliases": list(agent.aliases)}}})
    k = next(k for k in config.load("keywords.yaml").keywords if k.id == "agent")
    assert k.aliases == []  # 0개도 검증 통과, 매칭만 안 됨
    assert "agent" not in KeywordMatcher(config.load("keywords.yaml")).match("agentic agents").keywords
    assert overlay.WARNINGS == []


def test_exclude_add_remove(adir):
    b = base("keywords.yaml").exclude
    put(adir, "keywords.yaml", {"exclude": {"add": ["코인"], "remove": [b[0]]}})
    ex = config.load("keywords.yaml").exclude
    assert "코인" in ex and b[0] not in ex and len(ex) == len(b)


def test_regenerate_flag_and_expansion_requests(adir):
    put(adir, "keywords.yaml", {"keywords": {"new-kw": {"name": "새 키워드"},
                                             "agent": {"regenerate_requested_at": "2026-12-01T00:00:00+00:00"},
                                             "eval": {"enabled": False, "regenerate_requested_at": "2026-12-01T00:00:00+00:00"}}})
    reqs = {r.id: r.reason for r in overlay.expansion_requests()}
    assert reqs == {"new-kw": "pending", "agent": "regenerate"}  # 꺼진 키워드는 확장하지 않음
    overlay.write_managed("agent", overlay.ManagedKeyword(for_name="AI 에이전트", definition="에이전트 정의 문장 열 자 이상",
                                                          aliases=["agent"], generated_at="2026-12-02T00:00:00+00:00"))
    assert {r.id for r in overlay.expansion_requests()} == {"new-kw"}  # 요청 뒤에 만들었으면 끝


def test_managed_rejects_bad_entry(adir):
    with pytest.raises(ValidationError):
        overlay.ManagedKeyword(for_name="x", definition="짧음", aliases=[], generated_at="t")


# ---------- 소스 ----------
def test_sources_disable_priority_options_add(adir):
    put(adir, "sources.yaml", {
        "enabled": {"aitimes": False, "techbridge": False},
        "priority": {"openai": "high"},
        "added_text": [{"id": "hn", "name": "Hacker News", "kind": "curation", "fetch": "hackernews",
                        "hackernews": {"min_points": 200}, "enabled": True}],
        "options": {"hn": {"hackernews": {"max_per_day": 5}}},
        "tracked": {"add": ["huggingface/transformers"]},
    })
    s = config.load("sources.yaml")
    by = {x.id: x for x in [*s.text, *s.video]}
    assert not by["aitimes"].is_enabled and not by["techbridge"].is_enabled
    assert by["openai"].priority == "high" and by["anthropic"].priority == "normal"
    assert by["hn"].is_enabled and by["hn"].hackernews.min_points == 200 and by["hn"].hackernews.max_per_day == 5
    assert "huggingface/transformers" in {t.repo for t in s.github.tracked}


# ---------- 잘못된 파일: 그 파일만 기본값 + 경고 ----------
@pytest.mark.parametrize("name,content", [
    ("keywords.yaml", "keywords: [이건: 목록"),  # YAML 오류
    ("keywords.yaml", "keywords:\n  agent:\n    colour: red\n"),  # 알 수 없는 칸
    ("keywords.yaml", "keywords:\n  BAD ID:\n    name: x\n"),  # 결과 검증 실패(id 형식)
    ("sources.yaml", "enabled:\n  nope: false\n"),  # 없는 소스
    ("sources.yaml", "added_text:\n  - {id: x, name: x, kind: news, fetch: feed_full}\n"),  # feed 없음
])
def test_bad_overlay_falls_back_with_warning(adir, name, content, capsys):
    (adir / name).write_text(content, encoding="utf-8")
    target = "keywords.yaml" if name == "keywords.yaml" else "sources.yaml"
    assert config.load(target) == base(target)
    assert overlay.WARNINGS and "기본값으로 진행" in capsys.readouterr().err
    st = overlay.status()
    assert st["errors"] and st["hash"]


def test_bad_keywords_overlay_does_not_break_sources(adir):
    (adir / "keywords.yaml").write_text("keywords: [", encoding="utf-8")
    put(adir, "sources.yaml", {"enabled": {"aitimes": False}})
    assert not next(s for s in config.load("sources.yaml").text if s.id == "aitimes").is_enabled


def test_hash_changes_with_files(adir):
    assert overlay.file_hash() is None
    put(adir, "sources.yaml", {"enabled": {"aitimes": False}})
    h1 = overlay.file_hash()
    put(adir, "sources.yaml", {"enabled": {"aitimes": True}})
    assert h1 and overlay.file_hash() != h1
    (adir / overlay.MANAGED_FILE).write_text("keywords: {}\n", encoding="utf-8")  # 시스템 파일은 해시 대상 아님
    h2 = overlay.file_hash()
    os.remove(adir / overlay.MANAGED_FILE)
    assert overlay.file_hash() == h2


# ---------- nightly: 덮어쓰기 기록, 꺼진 소스 ----------
def test_nightly_records_overlay(adir, tmp_path):
    from trendsit import ops
    from trendsit.core.db import DB

    put(adir, "sources.yaml", {"enabled": {"aitimes": False}})
    (adir / "keywords.yaml").write_text("keywords: [", encoding="utf-8")
    db = DB(tmp_path / "t.db")
    cfg = config.OpsConfig(start_day=date(2026, 10, 1), max_catchup_days=1, weekly_lock_wait_min=1, step_timeout_min=1,
                           video_timeout_min=1, weekly_timeout_min=1)
    from datetime import datetime

    from trendsit.core.db import KST

    ops._nightly_locked(db, cfg, date(2026, 10, 1), datetime(2026, 10, 2, 2, 0, tzinfo=KST),
                        lambda cmd, t: (0, "", ""), tmp_path)
    import json

    row = db.conn.execute("SELECT id, summary_json FROM runs WHERE kind='nightly'").fetchone()
    ov = json.loads(row["summary_json"])["config_overlay"]
    assert ov["hash"] == overlay.file_hash() and ov["errors"]
    att = db.conn.execute("SELECT text FROM steps WHERE run_id=? AND attention=1", (row["id"],)).fetchall()
    assert any("덮어쓰기 오류" in r["text"] for r in att)


def test_sync_sources_marks_disabled(adir, tmp_path):
    from trendsit.collect.run import sync_sources
    from trendsit.core.db import DB

    db = DB(tmp_path / "t.db")
    sync_sources(db, base("sources.yaml"))
    put(adir, "sources.yaml", {"enabled": {"aitimes": False, "techbridge": False}})
    sync_sources(db, config.load("sources.yaml"))
    rows = dict(db.conn.execute("SELECT id, enabled FROM sources").fetchall())
    assert rows["aitimes"] == 0 and rows["techbridge"] == 0 and rows["openai"] == 1
    sync_sources(db, base("sources.yaml"))  # 다시 켜면 1
    assert dict(db.conn.execute("SELECT id, enabled FROM sources").fetchall())["aitimes"] == 1


def test_collect_refuses_disabled_source_by_name(adir, tmp_path):
    from trendsit.collect.run import collect

    put(adir, "sources.yaml", {"enabled": {"techbridge": False}})
    with pytest.raises(config.ConfigError, match="꺼진 소스"):
        collect(date(2026, 11, 1), date(2026, 11, 2), only="techbridge", data_dir=tmp_path)
