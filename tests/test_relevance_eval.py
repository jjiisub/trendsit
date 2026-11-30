"""관련성 평가셋 도구(eval/relevance_sample.py, eval/label.py, eval/score_relevance.py). 임시 폴더의 가짜 데이터만 쓴다."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

from eval import label, relevance_sample, score_relevance
from eval.relevance_common import LABEL_COLUMNS, boundary_ids, drop_tags, keyword_help, wrap

CRITERIA_MD = """# 관련성 라벨 기준 v1

## 2. 키워드 표
| keyword_id | 정의 | 해당하는 글 | 해당 안 하는 글 |
|---|---|---|---|
| `alpha` | 알파 정의 | 알파 글 | 아님 |
| `beta` | 베타 정의 | 베타 글 | 아님 |

## 4. drop 유형 tag
| tag | 정의 | 출처 |
|---|---|---|
| `홍보` | 홍보 글 | 113 |
| `지역소식` | 지역 기사 | 데이터 |

## 5. 경계 사례 (DB 실제 글)
| id | 소스 | 제목 | 판정 | keyword_ids / tag | 근거 | 참고 |
|---|---|---|---|---|---|---|
| 5 | ko1 | 제목 \\| 파이프 | d | 홍보 | 같은 내용 ko2 7도 같은 판정 | keep keyword_pass 0.3 |

## 6. 입력
"""

KEYWORDS_YAML = """keywords:
  - id: alpha
    canonical: 알파
    aliases: [alpha]
  - id: beta
    canonical: 베타
    aliases: [beta]
exclude: [주가]
"""


def rec(i: int, source: str = "ko1", lang: str = "ko", decision: str = "keep", reason: str = "keyword_pass",
        score: float | None = 0.5, card: str = "") -> dict:
    title = f"한국어 제목 {i}" if lang == "ko" else f"English title {i}"
    return {"id": i, "source": source, "channel": "text", "lang": lang, "title": title, "url": f"https://x/{i}",
            "published_at": "2026-11-03T10:00:00+09:00", "day": "2026-11-03", "week": "2026-W45",
            "text_head": f"본문 {i} " * 5, "summary_feed": "", "keyword_status": "pass", "keyword_reason": "",
            "score_v0": score, "decision_v0": decision, "reason_v0": reason, "keyword_id_v0": "alpha",
            "card_relevance": card, "card_relevance_reason": "", "card_fallback": None}


def population() -> list[dict]:
    """층마다 넉넉한 가짜 모집단: 큰 소스 2개 + 작은 소스 3개, 영어 일부."""
    out, i = [], 1
    for _ in range(200):  # 통과, 점수 0.45 이상
        out.append(rec(i, "ko1" if i % 2 else "ko2", score=0.5 + (i % 10) / 100))
        i += 1
    for _ in range(60):  # 경계 띠
        out.append(rec(i, "ko1", lang="en" if i % 3 == 0 else "ko", score=0.30 + (i % 15) / 100))
        i += 1
    for _ in range(50):  # 탈락
        out.append(rec(i, "ko2", lang="en" if i % 2 else "ko", decision="drop",
                       reason="no_keyword" if i % 2 else "low_similarity", score=0.2))
        i += 1
    for _ in range(15):  # 제외어
        out.append(rec(i, "ko1", decision="drop", reason="excluded:주가", score=0.4))
        i += 1
    for src in ("en_a", "en_b", "en_c"):
        for _ in range(8):
            out.append(rec(i, src, lang="en", score=0.5))
            i += 1
    return out


# ---------- ① 표본 ----------
def test_quotas_match_113():
    assert relevance_sample.quotas(120) == {"random": 42, "border": 30, "dropped": 24, "excluded": 6, "minority": 18}
    for n in (7, 33, 100):
        assert sum(relevance_sample.quotas(n).values()) == n


def test_draw_is_deterministic_and_strata_valid():
    pop = population()
    a, _ = relevance_sample.draw(pop, 120, seed=1, exclude={3, 250})
    b, _ = relevance_sample.draw(pop, 120, seed=1, exclude={3, 250})
    c, _ = relevance_sample.draw(pop, 120, seed=2, exclude={3, 250})
    ids = lambda s: [(r["id"], st) for r, st in s]  # noqa: E731
    assert ids(a) == ids(b)
    assert ids(a) != ids(c)
    assert len(a) == 120 and len({r["id"] for r, _ in a}) == 120  # 한 글은 한 층에만
    assert not {r["id"] for r, _ in a} & {3, 250}
    counts = {}
    minority = relevance_sample.auto_minority([r for r in pop if r["id"] not in {3, 250}], 0.10)
    assert minority == {"en_a", "en_b", "en_c"}
    for r, st in a:
        counts[st] = counts.get(st, 0) + 1
        assert relevance_sample.eligible(r, st, (0.30, 0.45), minority)
    assert counts == relevance_sample.quotas(120)
    assert sum(r["lang"] == "en" for r, _ in a) >= 30
    srcs = [r["source"] for r, st in a if st == "minority"]
    assert all(srcs.count(s) >= 4 for s in minority)  # 18건을 세 소스에 고르게


def test_english_minimum_swaps_only_non_random():
    pop = population()
    base, _ = relevance_sample.draw(pop, 120, seed=5, exclude=set(), en_min=0)
    more, _ = relevance_sample.draw(pop, 120, seed=5, exclude=set(), en_min=60)
    rand = lambda s: sorted(r["id"] for r, st in s if st == "random")  # noqa: E731
    assert rand(base) == rand(more)
    assert sum(r["lang"] == "en" for r, _ in more) >= 60


def test_shortfall_stops_with_reason():
    pop = [r for r in population() if not r["reason_v0"].startswith("excluded:")][:-20] + [
        rec(9001, decision="drop", reason="excluded:주가")]
    with pytest.raises(relevance_sample.Shortfall) as e:
        relevance_sample.draw(pop, 120, seed=1, exclude=set())
    assert any("excluded 층" in p for p in e.value.problems)
    with pytest.raises(relevance_sample.Shortfall) as e:
        relevance_sample.draw(population(), 120, seed=1, exclude=set(), en_min=500)
    assert "영어" in e.value.problems[0]


def test_criteria_parsing(tmp_path):
    p = tmp_path / "relevance_v1.md"
    p.write_text(CRITERIA_MD, encoding="utf-8")
    assert boundary_ids(p, {"ko1", "ko2"}) == {5, 7}
    assert [t for t, _ in drop_tags(p)] == ["홍보", "지역소식"]
    assert keyword_help(p) == {"alpha": "알파 글", "beta": "베타 글"}


def make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE sources (id TEXT PRIMARY KEY);
    CREATE TABLE items (id INTEGER PRIMARY KEY, source_id TEXT, channel TEXT, title TEXT, url TEXT,
        published_at TEXT, day TEXT, week TEXT, summary_feed TEXT, filter_status TEXT, filter_reason TEXT);
    CREATE TABLE item_texts (item_id INTEGER PRIMARY KEY, text TEXT);
    CREATE TABLE item_relevance (item_id INTEGER PRIMARY KEY, score REAL, decision TEXT, reason TEXT, keyword_id TEXT);
    CREATE TABLE item_cards (item_id INTEGER, version INTEGER, card_json TEXT, fallback INTEGER);
    """)
    conn.executemany("INSERT INTO sources VALUES (?)", [(s,) for s in ("ko1", "ko2", "en_a", "gh")])
    for r in population():
        conn.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (r["id"], r["source"], "text", r["title"], r["url"], r["published_at"], "2026-11-03",
                      "2026-W45", "피드 요약", "pass", None))
        conn.execute("INSERT INTO item_texts VALUES (?,?)", (r["id"], "가" * 2500))
        conn.execute("INSERT INTO item_relevance VALUES (?,?,?,?,?)",
                     (r["id"], r["score_v0"], r["decision_v0"], r["reason_v0"], "alpha"))
        if r["decision_v0"] == "keep":
            conn.execute("INSERT INTO item_cards VALUES (?,1,?,0)",
                         (r["id"], json.dumps({"relevance": "high" if r["id"] % 2 else "mid"})))
    conn.execute("INSERT INTO items VALUES (9990,'gh','github','릴리스','u','2026-11-03','2026-11-03','w','','pass',NULL)")
    conn.execute("INSERT INTO items VALUES (9991,'ko1','text','기간 밖','u','2026-12-01','2026-12-01','w','','pass',NULL)")
    conn.execute("INSERT INTO items VALUES (9992,'ko1','text','시드 글 제목이 길게 이어지는 경우','u','2026-11-03',"
                 "'2026-11-03','w','','filtered','no_keyword')")  # 판정 없음(unscored)
    conn.commit()
    conn.close()


def test_sample_main_end_to_end(tmp_path):
    db = tmp_path / "t.db"
    make_db(db)
    crit = tmp_path / "relevance_v1.md"
    crit.write_text(CRITERIA_MD, encoding="utf-8")
    seed = tmp_path / "seed.csv"
    seed.write_text("source,title,expected,why\nko1,시드 글 제목이 길게,keep,x\n", encoding="utf-8")
    args = ["--from", "2026-11-01", "--to", "2026-11-30", "--db", str(db), "--criteria", str(crit),
            "--seed-labels", str(seed), "--snapshots", str(tmp_path / "snap"), "--labels-dir", str(tmp_path / "lab"),
            "--name", "t"]
    out = io.StringIO()
    assert relevance_sample.main(args, out=out) == 0, out.getvalue()
    snap = [json.loads(x) for x in (tmp_path / "snap" / "t" / "items.jsonl").read_text().splitlines()]
    ids = {r["id"] for r in snap}
    assert 9990 not in ids and 9991 not in ids and 9992 in ids  # github·기간 밖 제외
    unscored = next(r for r in snap if r["id"] == 9992)
    assert unscored["decision_v0"] == "" and unscored["reason_v0"] == "unscored" and unscored["score_v0"] is None
    assert all(len(r["text_head"]) == 2000 for r in snap if r["id"] != 9992)
    assert any(r["card_relevance"] == "high" for r in snap)
    with (tmp_path / "lab" / "t.todo.csv").open(encoding="utf-8") as f:
        todo = list(csv.DictReader(f))
    assert len(todo) == 120 and {"stratum", "item_id", "order"} <= set(todo[0])
    assert not {int(t["item_id"]) for t in todo} & {5, 7, 9992}  # 경계 사례·언급 id·seed 제외
    assert "층별" in out.getvalue() and "소스별" in out.getvalue() and "언어별" in out.getvalue()
    # 같은 seed로 다시 뽑으면 같은 목록(스냅숏 재사용)
    first = (tmp_path / "lab" / "t.todo.csv").read_text()
    assert relevance_sample.main(args, out=io.StringIO()) == 1  # 덮어쓰기 막음
    assert relevance_sample.main(args + ["--force"], out=io.StringIO()) == 0
    assert (tmp_path / "lab" / "t.todo.csv").read_text() == first
    # 기간이 좁아 부족하면 멈춤
    out2 = io.StringIO()
    assert relevance_sample.main(args[:4] + args[4:] + ["--force", "-n", "1000"], out=out2) == 2
    assert "멈춤" in out2.getvalue()


# ---------- ② 라벨 CLI ----------
def setup_label(tmp_path: Path, n: int = 5) -> tuple[list[str], Path]:
    snap_dir = tmp_path / "snap" / "t"
    snap_dir.mkdir(parents=True)
    recs = [rec(i, lang="en" if i % 2 else "ko", score=0.41, card="high") for i in range(1, n + 1)]
    recs[0]["text_head"] = ""
    recs[0]["summary_feed"] = "피드 요약만 있음"
    (snap_dir / "items.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs), encoding="utf-8")
    todo = tmp_path / "t.todo.csv"
    with todo.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["order", "item_id", "source", "lang", "title", "url", "stratum"])
        for o, r in enumerate(recs, 1):
            w.writerow([o, r["id"], r["source"], r["lang"], r["title"], r["url"], "border"])
    crit = tmp_path / "relevance_v1.md"
    crit.write_text(CRITERIA_MD, encoding="utf-8")
    kw = tmp_path / "keywords.yaml"
    kw.write_text(KEYWORDS_YAML, encoding="utf-8")
    out_csv = tmp_path / "relevance_v1.csv"
    args = ["relevance", "--todo", str(todo), "--snapshot", str(snap_dir / "items.jsonl"), "--out", str(out_csv),
            "--criteria", str(crit), "--keywords", str(kw)]
    return args, out_csv


def run_cli(args: list[str], keys: str, opened: list[str] | None = None) -> str:
    out = io.StringIO()
    label.main(args, inp=io.StringIO(keys), out=out, opener=(opened if opened is not None else []).append, width=200)
    return out.getvalue()


def read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_label_cli_records_undo_resume(tmp_path):
    args, out_csv = setup_label(tmp_path)
    opened: list[str] = []
    keys = "\n".join([
        "o", "h",
        "k", "2 1", "베타가 주제",          # 1번 keep beta;alpha
        "d", "", "광고 같음 ?",             # 2번 drop, tag 건너뜀
        "u",                                # 2번 되돌림
        "d", "1 2", "홍보와 지역",           # 2번 다시 drop
        "s",                                # 3번 나중에
        "q"]) + "\n"
    shown = run_cli(args, keys, opened)
    assert opened == ["https://x/1"]
    assert "[1/5] English title 1" in shown and "피드 요약: 피드 요약만 있음" in shown
    for hidden in ("0.41", "keyword_pass", "border", "high"):  # 점수·결정·층·카드 relevance는 가림
        assert hidden not in shown.replace("h 기준", "")
    rows = read(out_csv)
    assert list(rows[0]) == LABEL_COLUMNS
    assert [(r["item_id"], r["label"], r["keyword_ids"], r["tag"], r["why"]) for r in rows] == [
        ("1", "k", "beta;alpha", "", "베타가 주제"), ("2", "d", "", "홍보;지역소식", "홍보와 지역")]
    r0 = rows[0]
    assert (r0["score_v0"], r0["decision_v0"], r0["reason_v0"], r0["stratum"]) == ("0.41", "keep", "keyword_pass", "border")
    assert (r0["criteria_version"], r0["split"], r0["reason_grounded"], r0["relabel_of"]) == ("v1", "dev", "", "")
    assert "labeler" not in r0
    assert "이번 실행: keep 1 · drop 1" in shown
    # 이어 하기: 안 한 것(3번)부터
    shown2 = run_cli(args, "k\n1\n알파\nq\n")
    assert "[3/5] English title 3" in shown2
    assert [r["item_id"] for r in read(out_csv)] == ["1", "2", "3"]
    # 입력 끝(EOF)도 저장하고 종료
    run_cli(args, "d\n\n끝?\n")
    assert [r["item_id"] for r in read(out_csv)] == ["1", "2", "3", "4"]


def test_label_cli_validation_and_unsure_ratio(tmp_path):
    args, out_csv = setup_label(tmp_path, n=21)
    keys = "x\nk\n9\n1\n\n이유?\n" + "d\n\n애매 ?\n" * 19 + "d\n\n확실\nq\n"
    shown = run_cli(args, keys)
    assert "1~2 사이 번호로" in shown and "이유는 필수" in shown
    rows = read(out_csv)
    assert len(rows) == 21
    assert "20건 중 ? 20건(100%)" in shown and "기준 문서를 고칠 때" in shown
    assert "keep 1 · drop 20" in shown


def test_wrap_counts_wide_chars():
    lines = wrap("가" * 30, 20)
    assert all(sum(2 for _ in x) <= 20 for x in lines) and "".join(lines) == "가" * 30
    assert wrap("abc def ghi", 10) == ["abc def", "ghi"]


# ---------- ③ 채점 ----------
def test_score_hand_computed(tmp_path):
    # 사람 k: 1,2,3,4 / d: 5,6,7,8.  filter keep: 1,2,3,5 → TP3 FP1 FN1 TN3
    # 카드: 1 high, 2 mid, 3 low, 5 high, 4·6·7·8 없음 → high: TP1 FP1 FN3 TN3 / high+mid: TP2 FP1 FN2 TN3
    snap = {
        1: rec(1, decision="keep", card="high"), 2: rec(2, decision="keep", card="mid"),
        3: rec(3, decision="keep", card="low"), 4: rec(4, decision="drop", reason="no_keyword"),
        5: rec(5, decision="keep", card="high"), 6: rec(6, decision="drop"), 7: rec(7, decision="", reason="unscored"),
        8: rec(8, lang="en", decision="drop"),
    }
    labels = [{"item_id": str(i), "label": "k" if i <= 4 else "d", "stratum": "random" if i in (1, 5) else "border",
               "why": "x", "keyword_ids": "", "tag": ""} for i in range(1, 9)]
    res = score_relevance.score(labels, snap)
    f = res["judges"]["filter"]["all"]
    assert (f["tp"], f["fp"], f["fn"], f["tn"]) == (3, 1, 1, 3)
    assert f["precision"] == pytest.approx(0.75) and f["recall"] == pytest.approx(0.75) and f["f1"] == pytest.approx(0.75)
    lo, hi = f["precision_ci"]  # Wilson 3/4: 0.3006, 0.9544
    assert lo == pytest.approx(0.3006, abs=1e-3) and hi == pytest.approx(0.9544, abs=1e-3)
    h = res["judges"]["card_high"]["all"]
    assert (h["tp"], h["fp"], h["fn"], h["tn"]) == (1, 1, 3, 3)
    assert h["f1"] == pytest.approx(2 * 0.5 * 0.25 / 0.75)
    hm = res["judges"]["card_high_mid"]["all"]
    assert (hm["tp"], hm["fp"], hm["fn"], hm["tn"]) == (2, 1, 2, 3)
    co = res["judges"]["card_high"]["carded_only"]  # 카드 있는 1,2,3,5만
    assert (co["tp"], co["fp"], co["fn"], co["tn"]) == (1, 1, 2, 0)
    r = res["judges"]["filter"]["random"]
    assert (r["n"], r["tp"], r["fp"]) == (2, 1, 1)
    assert res["judges"]["filter"]["lang"]["en"]["tn"] == 1
    assert sorted((k, e[1]["item_id"]) for k, e in [(x[0], x) for x in res["judges"]["filter"]["errors"]]) == [
        ("FN", "4"), ("FP", "5")]
    assert res["unscored"]["d"] == 1 and sum(res["no_card"].values()) == 4
    md = score_relevance.render(res, tmp_path / "l.csv", tmp_path / "s.jsonl", "2026-11-24")
    assert "층화 표본" in md and "랜덤 층만" in md and "| 사람 k | 3 | 1 |" in md and "drop으로 셌다" in md


def test_score_main_writes_report(tmp_path):
    snap = tmp_path / "items.jsonl"
    snap.write_text("\n".join(json.dumps(rec(i, decision="keep" if i % 2 else "drop")) for i in range(1, 5)),
                    encoding="utf-8")
    lab = tmp_path / "relevance_v1.csv"
    with lab.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LABEL_COLUMNS + ["labeler"])
        w.writeheader()
        for i in range(1, 5):
            w.writerow({"item_id": i, "label": "k", "split": "dev", "stratum": "random", "why": "x"})
        w.writerow({"item_id": 2, "label": "d", "split": "dev", "labeler": "some-model", "why": "모델 라벨"})
    out = io.StringIO()
    rep = tmp_path / "r.md"
    assert score_relevance.main(["--labels", str(lab), "--snapshot", str(snap), "--out", str(rep)], out=out) == 0
    assert "사람 라벨 4건" in out.getvalue() and rep.exists()
    assert "TP 2 FP 0 FN 2" in out.getvalue()  # 모델 라벨 줄은 세지 않음


# ---------- ①-2 표본 늘리기(dev 120 → 200), dev·test 겹침 없음 ----------
def test_draw_prior_extends_to_total_quotas():
    pop = population()
    base, _ = relevance_sample.draw(pop, 80, seed=1, exclude={3})
    again, _ = relevance_sample.draw(pop, 80, seed=1, exclude={3}, prior=[])
    assert [(r["id"], s) for r, s in base] == [(r["id"], s) for r, s in again]  # prior 없으면 예전과 같음
    more, _ = relevance_sample.draw(pop, 120, seed=9, exclude={3}, prior=base)
    assert len(more) == 40 and not {r["id"] for r, _ in more} & {r["id"] for r, _ in base}
    total = base + more
    assert Counter(s for _, s in total) == Counter(relevance_sample.quotas(120))
    minority = relevance_sample.auto_minority([r for r in pop if r["id"] != 3], 0.10)
    for r, st in more:
        assert relevance_sample.eligible(r, st, (0.30, 0.45), minority) and r["id"] != 3
    assert sum(r["lang"] == "en" for r, _ in total) >= 30


def test_sample_main_extend_keeps_bytes_and_test_split_disjoint(tmp_path):
    db = tmp_path / "t.db"
    make_db(db)
    crit = tmp_path / "relevance_v1.md"
    crit.write_text(CRITERIA_MD, encoding="utf-8")
    common = ["--db", str(db), "--criteria", str(crit), "--seed-labels", str(tmp_path / "none.csv"),
              "--snapshots", str(tmp_path / "snap"), "--labels-dir", str(tmp_path / "lab")]
    dev = common + ["--from", "2026-11-01", "--to", "2026-11-30", "--name", "dev"]
    assert relevance_sample.main(dev + ["-n", "80"], out=io.StringIO()) == 0
    todo = tmp_path / "lab" / "dev.todo.csv"
    before = todo.read_bytes()
    snap_before = (tmp_path / "snap" / "dev" / "items.jsonl").read_bytes()
    out = io.StringIO()
    assert relevance_sample.main(dev + ["-n", "120", "--extend"], out=out) == 0, out.getvalue()
    after = todo.read_bytes()
    assert after.startswith(before)  # 기존 줄은 바이트 그대로
    assert (tmp_path / "snap" / "dev" / "items.jsonl").read_bytes() == snap_before  # 스냅숏 다시 안 만듦
    rows = list(csv.DictReader(io.StringIO(after.decode())))
    assert [int(r["order"]) for r in rows] == list(range(1, 121))
    assert len({r["item_id"] for r in rows}) == 120
    assert Counter(r["stratum"] for r in rows) == Counter(relevance_sample.quotas(120))
    assert "기존 80건 유지, 40건 추가" in out.getvalue()
    assert relevance_sample.main(dev + ["-n", "120", "--extend"], out=io.StringIO()) == 1  # 이미 다 참
    assert relevance_sample.main(dev + ["-n", "200", "--extend", "--force"], out=io.StringIO()) == 1
    # test: 같은 모집단이어도 dev todo의 글은 뽑지 않는다
    test = common + ["--from", "2026-11-01", "--to", "2026-11-30", "--name", "test", "--seed", "47",
                     "--exclude-todo", str(todo)]
    out = io.StringIO()
    # 같은 가짜 모집단에서 dev 120건을 빼고 뽑는다(작은 소스 24건이 dev에서 대부분 빠져 소수 소스를 ko1로 지정)
    assert relevance_sample.main(test + ["-n", "60", "--en-min", "10", "--minority", "ko1"], out=out) == 0, out.getvalue()
    trows = list(csv.DictReader((tmp_path / "lab" / "test.todo.csv").open(encoding="utf-8")))
    assert len(trows) == 60 and not {r["item_id"] for r in trows} & {r["item_id"] for r in rows}
    assert "다른 표본 120건" in out.getvalue()
