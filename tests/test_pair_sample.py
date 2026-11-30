"""묶기 평가셋 쌍 표본(eval/pair_sample.py). 가짜 쌍만 쓴다(DB·임베딩 없음)."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from pathlib import Path

import pytest

from eval import pair_sample as ps

TH = dict(border=0.65, auto=0.80, below_from=0.50, cross_min=0.50)


def pair(week: str, a: str, b: str, sim: float, ch=("text", "text"), langs=("ko", "ko"), names=(), same=False,
         exact=True, same_as=False) -> dict:
    a, b = sorted((a, b))
    return {"pair_id": ps.pair_id(week, a, b), "week": week, "a": a, "b": b, "sim": sim, "sim_source": "run",
            "exact_sim": exact, "channels": sorted(ch), "langs": sorted(langs), "specific_names": list(names),
            "route_v0": "none", "cluster_same_v0": same, "decide_v0": None, "decide_confidence_v0": None,
            "same_as": same_as}


def population(week: str = "2026-W45", n_members: int = 120) -> list[dict]:
    """구성원 n개의 모든 쌍. 유사도는 (i, j)로 정해지는 값, 일부는 이름 공유·교차."""
    out = []
    for i in range(n_members):
        for j in range(i + 1, n_members):
            h = (i * 7919 + j * 104729) % 1000 / 1000
            sim = round(0.2 + 0.75 * h, 4)
            ch = ("text", "video") if (i + j) % 17 == 0 else ("text", "text")
            langs = ("ko", "en") if (i * j) % 11 == 0 else ("ko", "ko")
            names = ("GPT-9",) if (i + 2 * j) % 23 == 0 else ()
            out.append(pair(week, f"it:{i}", f"it:{j}", sim, ch, langs, names, same=sim >= 0.8))
    return out


def test_quotas_match_114():
    assert ps.quotas(150) == {"judge": 45, "auto": 30, "below": 30, "name": 23, "cross": 15, "random": 7}
    assert ps.quotas(80) == {"judge": 24, "auto": 16, "below": 16, "name": 12, "cross": 8, "random": 4}
    assert ps.quotas(100) == {"judge": 30, "auto": 20, "below": 20, "name": 15, "cross": 10, "random": 5}


def test_draw_deterministic_strata_and_cap():
    pop = population()
    a, notes = ps.draw(pop, 150, seed=1, cap=4, **TH)
    b, _ = ps.draw(pop, 150, seed=1, cap=4, **TH)
    c, _ = ps.draw(pop, 150, seed=2, cap=4, **TH)
    ids = lambda s: [(p["pair_id"], st) for p, st in s]  # noqa: E731
    assert ids(a) == ids(b) and ids(a) != ids(c) and notes == []
    assert len({p["pair_id"] for p, _ in a}) == 150
    assert Counter(st for _, st in a) == Counter(ps.quotas(150))
    for p, st in a:
        assert ps.eligible(p, st, **TH)
    per = Counter(x for p, _ in a for x in (p["a"], p["b"]))
    assert max(per.values()) <= 4


def test_eligibility_rules():
    assert ps.eligible(pair("w", "it:1", "it:2", 0.65), "judge", **TH)
    assert not ps.eligible(pair("w", "it:1", "it:2", 0.80), "judge", **TH)
    assert ps.eligible(pair("w", "it:1", "it:2", 0.80), "auto", **TH)
    assert ps.eligible(pair("w", "it:1", "it:2", 0.50), "below", **TH)
    assert not ps.eligible(pair("w", "it:1", "it:2", 0.65), "below", **TH)
    assert ps.eligible(pair("w", "it:1", "it:2", 0.3, names=("X 2",)), "name", **TH)
    assert not ps.eligible(pair("w", "it:1", "it:2", 0.3, names=("X 2",), same=True), "name", **TH)  # 묶인 쌍은 아님
    assert not ps.eligible(pair("w", "it:1", "it:2", 0.9), "name", **TH)
    assert ps.eligible(pair("w", "it:1", "vd:a", 0.55, ch=("text", "video")), "cross", **TH)
    assert ps.eligible(pair("w", "it:1", "it:2", 0.55, langs=("ko", "en")), "cross", **TH)
    assert not ps.eligible(pair("w", "it:1", "vd:a", 0.2, ch=("text", "video")), "cross", **TH)  # 먼 교차는 아님
    assert ps.eligible(pair("w", "it:1", "vd:a", 0.2, ch=("text", "video"), names=("Y",)), "cross", **TH)
    assert not ps.eligible(pair("w", "it:1", "it:2", 0.9), "cross", **TH)


CRITERIA_MD = """# 묶기 라벨 기준 v1

## 4. 경계 사례 (decide.csv 실제 쌍)
| week | a | b | a 제목 | b 제목 | 판정 | tag | 근거 | 판정기 |
|---|---|---|---|---|---|---|---|---|
| 2026-W45 | it:1 | it:2 | 가 | 나 | d | 후속 | 근거 | same |
| 2026-W45 | it:3 | rp:own/repo | 다 | 라 | s | 글-영상-레포 | 근거 | same |

- 글-영상의 `d` 쌍은 W45 it:4 / vd:kcflfXb6dBM(방법론 글 대 일반 논의 영상)을 참고한다.

## 5. 입력 형식과 기록 형식
| 2026-W45 | it:5 | it:6 | 표 밖 | x | d | | | |
"""


def test_exclusions(tmp_path):
    p = tmp_path / "same_event_v1.md"
    p.write_text(CRITERIA_MD, encoding="utf-8")
    bp = ps.boundary_pairs(p)
    assert bp == {frozenset(("it:1", "it:2")), frozenset(("it:3", "rp:own/repo")), frozenset(("it:4", "vd:kcflfXb6dBM"))}
    pairs = [pair("2026-W45", "it:1", "it:2", 0.7), pair("2026-W45", "it:3", "rp:own/repo", 0.7, ch=("text", "github")),
             pair("2026-W45", "it:4", "vd:kcflfXb6dBM", 0.7, ch=("text", "video")),
             pair("2026-W45", "rp:a/b", "rp:c/d", 0.9, ch=("github", "github")),
             pair("2026-W45", "it:7", "it:8", 0.95, same_as=True), pair("2026-W45", "it:9", "rp:x/y", 0.7, exact=False),
             pair("2026-W45", "it:5", "it:6", 0.7)]
    keep, why = ps.filter_pool(pairs, bp)
    assert [k["pair_id"] for k in keep] == ["2026-W45__it:5__it:6"]  # 경계 사례 절 밖의 표 줄은 제외 대상 아님
    assert sum(why.values()) == 6 and why["기준 문서 경계 사례"] == 3


def test_cap_shortfall_and_spill():
    # auto 쌍이 모두 한 구성원(it:0)에 몰림 → 상한 4로 auto 4쌍만 → 부족
    pop = [p for p in population() if p["sim"] < 0.8]
    pop += [pair("2026-W45", "it:0", f"it:{j}", 0.9, same=True) for j in range(1, 40)]
    with pytest.raises(ps.Shortfall) as e:
        ps.draw(pop, 150, seed=3, cap=4, **TH)
    assert any(x.startswith("auto 층") for x in e.value.problems)
    got, notes = ps.draw(pop, 150, seed=3, cap=4, spill=True, **TH)
    assert len(got) == 150 and notes and "auto 층 부족" in notes[0] and "judge" in notes[0]
    c = Counter(st for _, st in got)
    assert c["auto"] <= 4 and c["judge"] == 45 + (30 - c["auto"])
    assert max(Counter(x for p, _ in got for x in (p["a"], p["b"])).values()) <= 4


def fake_loader(weeks_pop: dict[str, list[dict]]):
    def load(db: Path, weeks: list[str]):
        pairs = [p for w in weeks for p in weeks_pop[w]]
        info = {}
        for p in pairs:
            for k in (p["a"], p["b"]):
                info[k] = {"id": k, "source": "ko1", "channel": "text", "lang": "ko", "title": f"제목 {k}",
                           "url": f"https://x/{k}", "published_at": "2026-11-03T10:00:00+09:00", "body": "본문"}
        return pairs, info, {w: {"run": "r", "members": 1, "pairs": 1, "stale_vec_members": [],
                                 "sim_check": {"stored_pairs_compared": 0, "diff_gt_1e-3": 0}} for w in weeks}
    return load


def test_main_end_to_end_and_dev_test_disjoint(tmp_path):
    crit = tmp_path / "c.md"
    crit.write_text(CRITERIA_MD, encoding="utf-8")
    loader = fake_loader({w: population(w, 90) for w in ("2026-W45", "2026-W46", "2026-W47", "2026-W48")})
    base = ["--criteria", str(crit), "--snapshots", str(tmp_path / "snap"), "--labels-dir", str(tmp_path / "lab")]
    dev = base + ["--weeks", "2026-W45,2026-W46", "-n", "150", "--name", "dev"]
    test = base + ["--weeks", "2026-W47,2026-W48", "-n", "80", "--name", "test", "--seed", "47"]
    out = io.StringIO()
    assert ps.main(dev, out=out, loader=loader) == 0, out.getvalue()
    assert ps.main(test, out=io.StringIO(), loader=loader) == 0
    with (tmp_path / "lab" / "dev.todo.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == ps.TODO_COLUMNS and len(rows) == 150
    assert all(r["pair_id"] == f"{r['week']}__{r['a']}__{r['b']}" and r["a"] < r["b"] for r in rows)
    snap = [json.loads(x) for x in (tmp_path / "snap" / "dev" / "pairs.jsonl").read_text().splitlines()]
    assert [s["pair_id"] for s in snap] == [r["pair_id"] for r in rows]
    assert {"pair_id", "week", "a", "b", "sim", "cluster_same_v0", "decide_v0"} <= set(snap[0])
    assert {"id", "source", "lang", "title", "url", "published_at", "body"} <= set(snap[0]["a"])
    assert "sim" not in rows[0] and "cluster_same_v0" not in rows[0]  # todo에는 파이프라인 결과 없음
    with (tmp_path / "lab" / "test.todo.csv").open(encoding="utf-8") as f:
        trows = list(csv.DictReader(f))
    assert len(trows) == 80 and not {r["pair_id"] for r in rows} & {r["pair_id"] for r in trows}
    assert {r["week"] for r in rows} <= {"2026-W45", "2026-W46"} and {r["week"] for r in trows} <= {"2026-W47", "2026-W48"}
    # 덮어쓰기 막음, --force로 다시 만들면 같은 목록
    first = (tmp_path / "lab" / "dev.todo.csv").read_text()
    assert ps.main(dev, out=io.StringIO(), loader=loader) == 1
    assert ps.main(dev + ["--force"], out=io.StringIO(), loader=loader) == 0
    assert (tmp_path / "lab" / "dev.todo.csv").read_text() == first
    # 못 채우면 멈춤(파일 안 씀)
    out2 = io.StringIO()
    assert ps.main(base + ["--weeks", "2026-W45", "-n", "5000", "--name", "big"], out=out2, loader=loader) == 2
    assert "멈춤" in out2.getvalue() and not (tmp_path / "lab" / "big.todo.csv").exists()
