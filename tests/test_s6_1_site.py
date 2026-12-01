"""S6-1 작은 보완(S-1): 홈 탭 앵커, 키워드 캡, 실행 1건 메타, 출처 단일 목록, 레포 메타, 대체 계획 표시, backup.
새 토픽 v2 화면(절 구조·타일·표·슬라이드)은 tests/test_s6_1_write.py(작성 로직) + S-3에서 이 파일에 더한다.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_export import make_db
from trendsit.core.db import DB, backup_conn
from trendsit.export import build as export_build

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "site_src" / "build.py"
FIXTURE = ROOT / "tests" / "fixtures" / "site" / "site.json"
V2_FIXTURE = ROOT / "tests" / "fixtures" / "s6_1" / "site_v2.json"


def run_build(data: Path, out: Path):
    return subprocess.run([sys.executable, str(BUILD), "--data", str(data), "--out", str(out)], capture_output=True, text=True)


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("s6_1_fx") / "site"
    r = run_build(FIXTURE, out)
    assert r.returncode == 0, r.stderr
    return out


def home_html(site: Path) -> str:
    return (site / "index.html").read_text(encoding="utf-8")


# ---------- 5.1-1 홈 탭 앵커 ----------
def test_tab_anchor_spans_above_tabs_nav(site):
    """2026-12-01 종이 디자인: 판 두 개(section#topics·#repos)가 :target 대상이고, 색인 탭(nav.tabs)은 판 바로 위. 탭 클릭 scrollY 차는 check.py(C-10)가 잰다."""
    html = home_html(site)
    tabs_idx = html.index('<nav class="tabs"')
    panels = [m.start() for m in re.finditer(r'<section class="board panel[^"]*" id="(topics|repos)"', html)]
    assert len(panels) == 2 and all(i > tabs_idx for i in panels)
    ids = re.findall(r' id="([^"]+)"', html)
    assert ids.count("topics") == 1 and ids.count("repos") == 1
    assert '<a class="tab t-topics" href="#topics">' in html and '<a class="tab t-repos" href="#repos">' in html


# ---------- 5.1-2 키워드 ----------
def test_keyword_topic_links_capped_at_5_with_overflow_count(site):
    html = (site / "keywords/index.html").read_text(encoding="utf-8")
    # 픽스처는 토픽 링크가 5개 미만이라 "외 n개"가 없음을 먼저 확인하고, 6개짜리를 따로 만들어 캡을 확인
    assert "외" not in html or "개</td>" not in html
    sys.path.insert(0, str(ROOT / "site_src"))
    import build as b

    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    topic_ids = [t["id"] for t in data["topics"]]
    many = (topic_ids * 3)[:7]
    data["keywords"]["items"].append({"id": "many", "name": "많은 키워드", "aliases": [], "mentions": [0, 0, 0], "topics": many})
    b.load(data)
    b.C.css_name = "x.css"
    import build_runs

    out = build_runs.render_keywords(b)
    assert out.count('<a href="/topic/') >= 5
    assert ", 외 2개" in out


# ---------- 5.1-3 실행 1건(S7a): 머리 레일 published와 run_weeks current ----------
def test_run_rail_published_and_run_weeks_current(tmp_path):
    db = make_db(tmp_path, published=("2026-W41",))
    site = export_build(db)
    run = next(r for r in site["runs"] if r["id"] == "r41")
    assert run["current"] is True and run["summary"]["published"] == 2
    assert next(w for w in site["run_weeks"] if w["week"] == "2026-w41")["current_run_id"] == "r41"
    sys.path.insert(0, str(ROOT / "site_src"))
    import build as b
    import build_runs

    b.load(site)
    b.C.css_name = "x.css"
    assert "발행 <b>2</b>" in build_runs.render_run(b, run)
    other = dict(run, id="x", current=False, summary=dict(run["summary"], published=None))
    assert "발행 <b>" not in build_runs.render_run(b, other)  # 현재판이 아니면 수치 글에 발행 없음


# ---------- 5.1-4 출처: 채널 머리 제거, 단일 목록 ----------
def test_source_list_is_single_list_without_channel_headers(site):
    html = (site / f"topic/{json.loads(FIXTURE.read_text(encoding='utf-8'))['topics'][0]['id']}/index.html").read_text(encoding="utf-8")
    assert "<h3" not in html and 'class="src-g"' not in html
    assert html.count('<ol class="srcs">') == 1


# ---------- 5.1-5 레포 메타 줄 ----------
def test_repo_meta_line_uses_slash_separator_not_middle_dot(site):
    """2026-12-01 종이 디자인: 레포 행 전체가 링크(이름 | 이번 주 별, 설명, 신호 글자). 메타를 가운뎃점으로 이어 붙이지 않는다."""
    html = (site / "week/2026-w40/index.html").read_text(encoding="utf-8")
    rows = re.findall(r'<a class="row rp"[^>]*>(.*?)</a></li>', html)
    assert rows and all('class="rp-n"' in r for r in rows)
    assert all("·" not in re.sub(r"<[^>]+>", "", m) for m in re.findall(r'<span class="rp-g">.*?</span>', html))
    assert any('<span class="u"> 이번 주 별</span>' in r for r in rows)


# ---------- 5.1-8 대체 계획 표시(S7a: 선별 source·plan fallback이 단계 줄에) ----------
def test_fallback_select_shows_meta_line_and_plan_step_shows_suffix(tmp_path):
    db = make_db(tmp_path, published=("2026-W41",))
    db.conn.execute("INSERT INTO steps(run_id, seq, t, role, kind, text, attention, detail) VALUES ('r41', 50, '2026-10-12T07:03:00+09:00', "
                    "'editor_select', 'code', '후보 9개 중 2개 선정', 0, '{\"source\": \"fallback\"}')")
    db.conn.execute("INSERT INTO plans(day, run_id, source, plan_json) VALUES ('2026-10-06','n1','fallback','{\"text_queue\": []}')")
    db.conn.commit()
    site = export_build(db)
    run = next(r for r in site["runs"] if r["id"] == "r41")
    sel = next(s for s in run["steps"] if s["name"] == "editor_select")
    assert sel["line"].endswith(" / fallback") and ["source", "fallback"] in sel["detail"][0]["items"]
    night = next(r for r in site["runs"] if r["id"] == "n1")
    plan = next(s for s in night["steps"] if s["name"] == "plan")
    assert " / fallback" in plan["line"]
    sys.path.insert(0, str(ROOT / "site_src"))
    import build as b
    import build_runs

    b.load(site)
    b.C.css_name = "x.css"
    assert "/ 대체 계획" in build_runs.render_run(b, run) and "/ 대체 계획" in build_runs.render_run(b, night)  # B1: fallback의 표시 이름


# ---------- 5.1-9 backup ----------
def test_backup_creates_consistent_copy_without_touching_original(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    db = DB(data_dir / "trendsit.db")
    db.conn.execute("INSERT INTO runs(id, kind, started_at) VALUES ('x','nightly','2026-10-12T00:00:00+09:00')")
    db.conn.commit()
    before = (data_dir / "trendsit.db").read_bytes()
    dest = tmp_path / "backup" / "20261012-0000-pre.db"
    backup_conn(db.conn, dest)  # 007-A1-13/A2-7: db.py 함수 하나(backup_conn)로, cmd_backup과 같은 경로
    assert dest.is_file()
    after = (data_dir / "trendsit.db").read_bytes()
    assert before == after
    copy = DB(dest)
    assert copy.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert copy.conn.execute("SELECT id FROM runs").fetchone()[0] == "x"


def test_backup_cli_does_not_apply_migrations_to_original(tmp_path, monkeypatch):
    """006-A2-21: open_db()는 원본에 스키마·마이그레이션을 적용함(C-11 위반 위험). cmd_backup은 원본을 날 것으로만
    열어야 한다: 트렌드싯 스키마가 전혀 없는 파일도(마이그레이션이 ALTER를 시도하면 실패) 그대로 백업된다."""
    import sqlite3

    from trendsit import cli_ops
    from trendsit.core import config as cfgmod

    monkeypatch.setattr(cfgmod, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    sqlite3.connect(tmp_path / "data" / "trendsit.db").execute("CREATE TABLE t(x)").connection.commit()
    before = (tmp_path / "data" / "trendsit.db").read_bytes()

    class Args:
        tag = None

    assert cli_ops.cmd_backup(Args()) == 0
    assert (tmp_path / "data" / "trendsit.db").read_bytes() == before  # steps 테이블이 생기지 않음(원본 불변)
    dest = next((tmp_path / "data" / "backup").iterdir())
    assert sqlite3.connect(dest).execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("t",)]


def test_backup_cli_rejects_existing_name(tmp_path, monkeypatch):
    from trendsit import cli_ops
    from trendsit.core import config as cfgmod

    monkeypatch.setattr(cfgmod, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    DB(tmp_path / "data" / "trendsit.db").conn.close()
    dest_dir = tmp_path / "data" / "backup"
    dest_dir.mkdir(parents=True)
    import datetime

    now = datetime.datetime.now(__import__("trendsit.core.db", fromlist=["KST"]).KST)
    existing = dest_dir / f"{now.strftime('%Y%m%d-%H%M')}-dup.db"
    existing.write_bytes(b"x")

    class Args:
        tag = "dup"

    assert cli_ops.cmd_backup(Args()) == 1


def test_backup_cli_handles_mkdir_failure_cleanly(tmp_path, monkeypatch):
    """006-C1-10: dest.parent.mkdir 실패(백업 폴더 자리에 파일이 있음)가 트레이스백 없이 메시지 한 줄 + 1로."""
    from trendsit import cli_ops
    from trendsit.core import config as cfgmod

    monkeypatch.setattr(cfgmod, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    DB(tmp_path / "data" / "trendsit.db").conn.close()
    (tmp_path / "data" / "backup").write_bytes(b"x")  # 폴더가 있어야 할 자리에 파일 → mkdir이 NotADirectoryError

    class Args:
        tag = None

    assert cli_ops.cmd_backup(Args()) == 1


def test_backup_cli_opens_original_read_only(tmp_path, monkeypatch):
    """006-C1-10: 원본을 mode=ro URI로 열어 쓰기 가능한 연결을 만들지 않는다(WAL 체크포인트로 원본이 바뀌는 것 방지)."""
    import sqlite3

    from trendsit import cli_ops
    from trendsit.core import config as cfgmod

    monkeypatch.setattr(cfgmod, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    DB(tmp_path / "data" / "trendsit.db").conn.close()
    seen = []
    real_connect = sqlite3.connect

    def spy(database, *a, **kw):
        seen.append((database, kw))
        return real_connect(database, *a, **kw)

    monkeypatch.setattr(sqlite3, "connect", spy)

    class Args:
        tag = None

    assert cli_ops.cmd_backup(Args()) == 0
    src_calls = [c for c in seen if c[1].get("uri")]  # mode=ro URI 연결만 uri=True로 연다(목적지 연결은 평범한 경로)
    assert src_calls and all("trendsit.db?mode=ro" in str(db) for db, _kw in src_calls)


def test_backup_cli_rejects_bad_tag_and_missing_db(tmp_path, monkeypatch):
    """006-A1-37: --tag에 경로 문자가 있거나 원본 DB가 없으면 1(빈 DB를 새로 만들어 백업하지 않음)."""
    from trendsit import cli_ops
    from trendsit.core import config as cfgmod

    monkeypatch.setattr(cfgmod, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()

    class Args:
        tag = "../x"

    assert cli_ops.cmd_backup(Args()) == 1
    assert not (tmp_path / "data" / "trendsit.db").exists()  # 검증만 하고 DB를 만들지 않음

    class Args2:
        tag = None

    assert cli_ops.cmd_backup(Args2()) == 1
    assert not (tmp_path / "data" / "trendsit.db").exists()  # 원본 없음 → open_db()로 새로 만들지 않고 거부


# ---------- A9: build 토픽(v2 픽스처, 5.8) ----------
@pytest.fixture(scope="module")
def site_v2(tmp_path_factory):
    # llamaindex 토픽의 슬라이드 이미지는 --data 파일 옆 slides/에서 build가 복사한다(5.6, 006-A2-6).
    # tests/fixtures/s6_1/slides/에 커밋된 이미지를 그대로 쓴다(실제 data/slides/는 안 건드림).
    sys.path.insert(0, str(ROOT / "site_src"))
    import build as b

    out = tmp_path_factory.mktemp("s6_1_v2") / "site"
    n = b.build(str(V2_FIXTURE), str(out))
    assert n > 0
    yield out


def _topic_html(site_v2, tid):
    return (site_v2 / "topic" / tid / "index.html").read_text(encoding="utf-8")


def test_a9_head_tiles_counts_0_to_4(site_v2):
    assert '<h2 class="side-h">핵심 수치' not in _topic_html(site_v2, "w41-agent-slop-state-machine")  # 0개
    assert 'class="figs n4"' in _topic_html(site_v2, "w41-embedding-gemma-2")
    assert 'class="figs n1"' in _topic_html(site_v2, "w41-openrig-multi-agent")
    assert 'class="figs n2"' in _topic_html(site_v2, "w41-claude-haiku-5-5")
    assert 'class="figs n3"' in _topic_html(site_v2, "w41-mistral-large-4")


def test_a9_table_bars_events_present(site_v2):
    assert "dg-table" in _topic_html(site_v2, "w41-claude-haiku-5-5")
    assert "dg-bars" in _topic_html(site_v2, "w41-embedding-gemma-2")
    assert "dg-events" in _topic_html(site_v2, "w41-openrig-multi-agent")


def test_a9_slide_and_video_timeline(site_v2):
    html = _topic_html(site_v2, "w40-llamaindex-context-layer")
    assert html.count('class="simg"') == 2
    assert 'loading="lazy"' in html and "&amp;t=" in html
    assert '<details class="vtl">' in html


def test_a9_check_marks_section_and_summary(site_v2):
    html = _topic_html(site_v2, "w41-claude-haiku-5-5")
    assert html.count('class="chk"') == 2  # 요약 끝 + 절 0 첫 단락 끝(공개 위치 2)
    summary = html.split('<p class="t-s">')[1].split("</p>")[0]
    assert summary.endswith('<a class="chk" href="#h-src">원문과 다를 수 있음</a>')  # 요약은 출처 목록으로
    assert "chk-list" not in html and not re.search(r'<span class="nb">약 \d+분</span>', html)  # 모음·읽는 시간 없음


def test_a9_single_section_topic_and_long_heading(site_v2):
    html = _topic_html(site_v2, "w41-agent-slop-state-machine")
    assert html.count('<section class="sec"') == 1
    long_html = _topic_html(site_v2, "w41-mistral-large-4")
    assert "세부 조건과 비교 대상을 함께 담아 평소보다 길게 쓴 절 제목" in long_html


def test_a9_no_broken_markup_across_all_topics(site_v2):
    sys.path.insert(0, str(ROOT / "site_src"))
    import check

    for f in sorted(site_v2.rglob("*.html")):
        p = check.parse(f)
        assert not p.mismatch and not p.open, f
