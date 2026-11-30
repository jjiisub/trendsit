"""라벨·확인 웹 화면(eval/label_web.py). 임시 폴더의 가짜 데이터와 127.0.0.1 임시 포트만 쓴다."""

from __future__ import annotations

import csv
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from eval import label, label_web, score_relevance
from eval.relevance_common import LABEL_COLUMNS

from .test_relevance_eval import CRITERIA_MD, KEYWORDS_YAML, rec

HIDDEN_KEYS = ["score_v0", "decision_v0", "reason_v0", "keyword_status", "keyword_reason", "keyword_id_v0",
               "card_relevance", "card_relevance_reason", "card_fallback", "stratum", "sim", "cluster_same_v0",
               "decide_v0", "votes", "majority", "unanimous", "n_unsure", "review_kind"]
STRATA = ["random", "dropped", "border", "excluded"]
OLD_COLUMNS = LABEL_COLUMNS[:-1]  # review_kind 열이 생기기 전 파일
PAIR_MD = """# 묶기 라벨 기준 v1

## 1. 정의
두 글이 같은 발표 하나를 다루면 같다(`s`). 다르면 `d`.

- 단위는 사건이다.

## 2. 판정 순서
1. **중심 사건?** 한 줄로 적는다.
2. **주체가 같은가?** 다르면 d.

## 3. 유형 tag
| tag | 정의 |
|---|---|
| `후속` | 뒤이은 조치 |
| `한영교차` | 한국어 대 영어 |

## 4. 경계 사례
| week | a | b |
|---|---|---|
| W1 | it:1 | it:2 |
"""
REL_IDS = ["1", "2", "3", "4", "5"]
PAIR_IDS = ["2026-W45__it:1__it:2", "2026-W45__it:3__it:4", "2026-W45__it:5__rp:x/y"]


def write_csv(path: Path, rows: list[dict], fields: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields or list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def answers(lab: list[str], kw: list[str], tag: list[str], why: list[str]) -> dict[str, str]:
    out = {}
    for s, a, k, t, y in zip(["opus", "gemini", "gpt"], lab, kw, tag, why, strict=True):
        out |= {f"label_{s}": a, f"kw_{s}": k, f"tag_{s}": t, f"why_{s}": y}
    return out


def cons_row(i: str, kind: str, ans: dict[str, str]) -> dict[str, str]:
    return {"id": i, "votes": "opus=x;gemini=x;gpt=x", "majority": "k", "unanimous": "0", "n_unsure": "0",
            "review_kind": kind} | ans


@pytest.fixture
def app(tmp_path: Path):
    data = tmp_path / "data"
    lab_dir, snap_dir = data / "labels", data / "snapshots"
    # 관련성 dev 스냅숏·todo
    recs = [rec(i, decision="drop" if i % 2 else "keep", reason="low_similarity", score=0.123456 + i / 1000,
                card="high" if i % 3 == 0 else "") for i in range(1, 6)]
    recs[0]["card_relevance_reason"] = "숨길 카드 이유"
    recs[1]["channel"], recs[1]["text_head"], recs[1]["summary_feed"] = "video", "", "영상 설명 " * 80
    (snap_dir / "relevance_v1_dev").mkdir(parents=True)
    (snap_dir / "relevance_v1_dev" / "items.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
    write_csv(lab_dir / "relevance_v1_dev.todo.csv",
              [{"order": n, "item_id": r["id"], "source": r["source"], "lang": r["lang"], "title": r["title"],
                "url": r["url"], "stratum": STRATA[n % 4]} for n, r in enumerate(recs, 1)])
    # 관련성 dev 합의: 1·2·3 갈림, 4·5 가린 채
    write_csv(lab_dir / "relevance_v1_dev.consensus.csv", [
        cons_row("1", "adjudicate", answers(["k", "k", "d"], ["alpha;beta", "beta", ""], ["", "", "홍보"],
                                            ["모델이유오퍼스", "모델이유제미나이", "모델이유지피티"])),
        cons_row("2", "adjudicate", answers(["d", "k", "d"], ["", "alpha", ""], ["홍보;본문이상", "", "지역소식"],
                                            ["a", "b", "c"])),
        cons_row("3", "adjudicate", answers(["k", "d", "d"], ["alpha", "", ""], ["", "홍보", "홍보"], ["a", "b", "c"])),
        cons_row("4", "audit", answers(["k"] * 3, ["alpha"] * 3, [""] * 3, ["감사숨김이유"] * 3)),
        cons_row("5", "audit", answers(["d"] * 3, [""] * 3, ["홍보"] * 3, ["감사숨김이유"] * 3)),
        cons_row("6", "", answers(["k"] * 3, ["alpha"] * 3, [""] * 3, ["안 봄"] * 3)),
    ])
    # 묶기 dev 스냅숏·합의
    def side(i: str, lang: str = "ko") -> dict:
        return {"id": i, "source": "src", "lang": lang, "title": f"제목 {i}", "url": f"https://x/{i}",
                "published_at": "2026-11-03T10:00:00+09:00", "body": "본문 " * 200}
    pairs = []
    for pid in PAIR_IDS:
        wk, a, b = pid.split("__")
        pairs.append({"pair_id": pid, "week": wk, "a": side(a), "b": side(b, "en"), "sim": 0.81234,
                      "cluster_same_v0": True, "decide_v0": "same_secret"})
    (snap_dir / "same_event_v1_dev").mkdir(parents=True)
    (snap_dir / "same_event_v1_dev" / "pairs.jsonl").write_text(
        "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in pairs), encoding="utf-8")
    write_csv(lab_dir / "same_event_v1_dev.consensus.csv", [
        cons_row(PAIR_IDS[0], "adjudicate", answers(["s", "s", "d"], ["", "", ""], ["한영교차", "", "후속"],
                                                    ["같은 출시", "같다", "다른 조치"])),
        cons_row(PAIR_IDS[1], "audit", answers(["d"] * 3, [""] * 3, ["후속"] * 3, ["쌍숨김이유"] * 3)),
        cons_row(PAIR_IDS[2], "audit", answers(["s"] * 3, [""] * 3, [""] * 3, ["쌍숨김이유"] * 3)),
    ])
    crit = tmp_path / "relevance_v1.md"
    crit.write_text(CRITERIA_MD.replace("| `지역소식` |", "| `본문이상` | 앞 300자가 다른 글 | 데이터 |\n| `지역소식` |")
                    .replace("## 2. 키워드 표", "## 1. 정의\n글의 주제가 정의에 해당하면 keep이다. 둘째 문장.\n\n"
                             "### 2.1 확정 해석\n- 해석 하나\n- 해석 둘\n\n## 2. 키워드 표")
                    .replace("## 5. 경계", "## 3. 판정 순서\n1. 첫 질문\n2. 둘째 질문\n\n## 5. 경계"), encoding="utf-8")
    pcrit = tmp_path / "same_event_v1.md"
    pcrit.write_text(PAIR_MD, encoding="utf-8")
    kw = tmp_path / "keywords.yaml"
    kw.write_text(KEYWORDS_YAML, encoding="utf-8")
    web = label_web.App(data, criteria=crit, pair_criteria=pcrit, keywords=kw)
    srv = label_web.make_server(web, 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield {"base": base, "labels": lab_dir / "relevance_v1.csv", "pairs": lab_dir / "same_event_v1.csv",
           "snap": snap_dir / "relevance_v1_dev" / "items.jsonl", "recs": recs, "dir": lab_dir, "snapdir": snap_dir}
    srv.shutdown()
    srv.server_close()


def call(base: str, method: str, path: str, body: dict | None = None, ctype: str = "application/json"):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if "json" in r.headers["Content-Type"] else raw.decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def post(app, bundle: str | None, body: dict):
    return call(app["base"], "POST", "/api/label", body | ({"bundle": bundle} if bundle else {}))


def state(app, bundle: str | None = None) -> dict:
    return call(app["base"], "GET", "/api/state" + (f"?b={bundle}" if bundle else ""))[1]


def rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or []), list(r)


def assert_hidden(st: dict) -> None:
    raw = json.dumps(st, ensure_ascii=False)
    for k in HIDDEN_KEYS:
        assert f'"{k}"' not in raw, k
    for s in STRATA:
        assert s not in raw, s
    assert "0.12" not in raw and "low_similarity" not in raw and "숨길 카드 이유" not in raw
    assert "0.81" not in raw and "same_secret" not in raw
    assert "keep_" not in raw and '"keep"' not in raw and '"drop"' not in raw and '"high"' not in raw


REL_ADJ, REL_AUD, REL_DIR = "relevance-dev-adjudicate", "relevance-dev-audit", "relevance-dev-direct"
PAIR_ADJ, PAIR_AUD = "same_event-dev-adjudicate", "same_event-dev-audit"


def test_binds_localhost_only():
    assert label_web.HOST == "127.0.0.1"


def test_index_is_self_contained(app):
    status, html = call(app["base"], "GET", "/")
    assert status == 200 and "<script>" in html and "<style>" in html
    assert "http://" not in html and "https://" not in html  # 외부 CDN·웹폰트 없음
    assert "@font-face" not in html


# ---------- 홈·묶음 ----------
def test_home_lists_bundles_and_not_ready(app):
    s, h = call(app["base"], "GET", "/api/home")
    assert s == 200
    by = {b["key"]: b for b in h["bundles"]}
    assert len(by) == 9 and by[REL_DIR]["kind"] == "direct"
    assert (by[REL_ADJ]["ready"], by[REL_ADJ]["total"], by[REL_ADJ]["done"]) == (True, 3, 0)
    assert (by[REL_AUD]["total"], by[PAIR_ADJ]["total"], by[PAIR_AUD]["total"]) == (2, 1, 2)
    for k in ("relevance-test-adjudicate", "same_event-test-audit"):
        assert not by[k]["ready"] and by[k]["total"] == 0 and "파일 없음" in by[k]["note"]
    st = state(app, "relevance-test-audit")
    assert st["ready"] is False and st["items"] == []
    s, r = post(app, "relevance-test-audit", {"item_id": "1", "label": "k", "keyword_ids": ["alpha"]})
    assert s == 400 and "준비 중" in r["error"]
    assert call(app["base"], "GET", "/api/state?b=nope")[0] == 400


def test_new_files_are_picked_up_without_restart(app):
    """B·A가 나중에 파일을 만들면 다음 요청에서 보인다."""
    d, sd = app["dir"], app["snapdir"]
    (sd / "relevance_v1_test").mkdir()
    (sd / "relevance_v1_test" / "items.jsonl").write_text(json.dumps(rec(7)) + "\n", encoding="utf-8")
    assert not state(app, "relevance-test-audit")["ready"]
    write_csv(d / "relevance_v1_test.consensus.csv", [
        cons_row("7", "audit", answers(["k"] * 3, ["alpha"] * 3, [""] * 3, ["x"] * 3)),
        cons_row("8", "audit", answers(["k"] * 3, ["alpha"] * 3, [""] * 3, ["x"] * 3))])  # 8은 스냅숏에 없음
    st = state(app, "relevance-test-audit")
    assert st["ready"] and [i["id"] for i in st["items"]] == ["7"] and "1건" in st["note"]
    s, _ = post(app, "relevance-test-audit", {"item_id": "7", "label": "k", "keyword_ids": ["alpha"]})
    assert s == 200 and rows(app["labels"])[1][0]["split"] == "test"
    home = {b["key"]: b for b in call(app["base"], "GET", "/api/home")[1]["bundles"]}
    assert home["relevance-test-audit"]["done"] == 1


def test_bundle_follows_todo_order(app):
    write_csv(app["dir"] / "relevance_v1_dev.todo.csv",
              [{"order": n, "item_id": i, "stratum": "random"} for n, i in enumerate(["3", "1", "2", "5", "4"], 1)])
    assert [i["id"] for i in state(app, REL_ADJ)["items"]] == ["3", "1", "2"]
    assert [i["order"] for i in state(app, REL_ADJ)["items"]] == [1, 2, 3]


# ---------- 숨김 ----------
def test_direct_state_hides_scores_decisions_cards_strata(app):
    st = state(app)  # b 없음 = 관련성 dev 직접 라벨(옛 화면 호환)
    assert st["bundle"] == REL_DIR and "models" not in st
    assert_hidden(st)
    item = st["items"][0]
    assert set(item) == {"id", "order", "title", "source", "date", "lang", "body", "body_kind", "url"}
    assert len(st["items"]) == 5 and item["date"] == "2026-11-03" and item["id"] == "1"
    video = st["items"][1]
    assert video["body_kind"] == "설명" and len(video["body"]) <= 300 and video["body"].startswith("영상 설명")
    assert [k["id"] for k in st["keywords"]] == ["alpha", "beta"] and st["keywords"][0]["help"] == "알파 글"
    assert st["keywords"][0]["def"] == "알파 정의"
    assert {"tag": "홍보", "def": "홍보 글"} in st["tags"]
    assert st["criteria"]["text"].startswith("# 관련성 라벨 기준 v1")
    summ = {s["title"]: s["items"] for s in st["criteria"]["summary"]}
    assert summ["한 줄 정의"] == ["글의 주제가 정의에 해당하면 keep이다."]
    assert summ["판정 순서"] == ["첫 질문", "둘째 질문"] and summ["확정 해석(2.1)"] == ["해석 하나", "해석 둘"]


def test_audit_state_has_no_model_answers(app):
    for b in (REL_AUD, PAIR_AUD):
        st = state(app, b)
        raw = json.dumps(st, ensure_ascii=False)
        assert "models" not in st and "숨김이유" not in raw and "opus" not in raw and "gemini" not in raw
        assert_hidden(st)
        assert st["why_required"] is False
    post(app, REL_AUD, {"item_id": "4", "label": "k", "keyword_ids": ["alpha"]})
    post(app, PAIR_AUD, {"pair_id": PAIR_IDS[1], "label": "d", "tags": ["후속"]})
    for b in (REL_AUD, PAIR_AUD):  # 저장한 뒤에도
        st = state(app, b)
        raw = json.dumps(st, ensure_ascii=False)
        assert "models" not in st and "숨김이유" not in raw and "opus" not in raw
        assert len(st["labels"]) == 1


def test_adjudicate_state_has_model_answers_only_there(app):
    st = state(app, REL_ADJ)
    assert_hidden(st)
    assert st["why_required"] is True and set(st["models"]) == {"1", "2", "3"}
    m = st["models"]["1"]
    assert [a["model"] for a in m] == ["opus", "gemini", "gpt"]
    assert m[0] == {"model": "opus", "label": "k", "keyword_ids": ["alpha", "beta"], "tag": [], "why": "모델이유오퍼스"}
    assert st["models"]["2"][0]["tag"] == ["홍보", "본문이상"]
    assert "감사숨김이유" not in json.dumps(st, ensure_ascii=False)  # 다른 묶음의 모델 답은 안 섞인다
    pst = state(app, PAIR_ADJ)
    assert_hidden(pst)
    assert pst["models"][PAIR_IDS[0]][2] == {"model": "gpt", "label": "d", "keyword_ids": [], "tag": ["후속"],
                                             "why": "다른 조치"}
    assert "models" not in state(app, REL_DIR)


def test_pair_state_view_and_criteria(app):
    st = state(app, PAIR_AUD)
    it = st["items"][0]
    assert set(it) == {"id", "order", "week", "a", "b"} and it["id"] == PAIR_IDS[1]
    assert set(it["a"]) == {"id", "title", "source", "date", "lang", "body", "url"}
    assert len(it["a"]["body"]) <= 300 and it["a"]["date"] == "2026-11-03" and it["b"]["lang"] == "en"
    assert st["tags"] == [{"tag": "후속", "def": "뒤이은 조치"}, {"tag": "한영교차", "def": "한국어 대 영어"}]
    c = st["criteria"]
    assert c["name"] == "same_event_v1.md" and c["text"].startswith("# 묶기 라벨 기준 v1")
    summ = {s["title"]: s["items"] for s in c["summary"]}
    assert summ["정의"] == ["두 글이 같은 발표 하나를 다루면 같다(`s`). 다르면 `d`."]
    assert summ["판정 순서"] == ["**중심 사건?** 한 줄로 적는다.", "**주체가 같은가?** 다르면 d."]


# ---------- 관련성 저장 ----------
def test_save_edit_delete_roundtrip(app):
    path = app["labels"]
    s, r = post(app, REL_DIR, {"item_id": 1, "label": "k", "keyword_ids": ["beta", "alpha"], "why": "주제가 베타",
                               "unsure": False})
    assert s == 200 and r["ok"] and not r["replaced"]
    s, r = post(app, REL_DIR, {"item_id": "2", "label": "d", "tag": ["홍보"], "why": "홍보 글", "unsure": True})
    assert s == 200
    fields, rs = rows(path)
    assert fields == LABEL_COLUMNS  # CLI와 같은 열, 같은 순서
    assert [x["item_id"] for x in rs] == ["1", "2"]
    a, b = rs
    assert a["label"] == "k" and a["keyword_ids"] == "beta;alpha" and a["tag"] == "" and a["why"] == "주제가 베타"
    assert b["label"] == "d" and b["tag"] == "홍보" and b["why"] == "홍보 글 ?" and b["keyword_ids"] == ""
    assert a["split"] == "dev" and a["criteria_version"] == "v1" and a["relabel_of"] == "" and a["review_kind"] == ""
    assert a["stratum"] == STRATA[1] and b["stratum"] == STRATA[2]  # 파일에는 남는다(화면에만 가림)
    assert a["decision_v0"] == "drop" and a["score_v0"] == str(app["recs"][0]["score_v0"])
    # 수정: 줄 교체(줄 수 그대로, 순서 유지)
    s, r = post(app, REL_DIR, {"item_id": "1", "label": "d", "tag": ["지역소식"], "why": "지역 기사?", "bad_body": True})
    assert s == 200 and r["replaced"]
    _, rs = rows(path)
    assert [x["item_id"] for x in rs] == ["1", "2"]
    assert rs[0]["label"] == "d" and rs[0]["tag"] == "본문이상;지역소식" and rs[0]["why"] == "지역 기사 ?"
    assert not path.with_suffix(".csv.tmp").exists()
    assert set(state(app)["labels"]["1"]) == {"label", "keyword_ids", "tag", "why", "labeled_at"}
    # 지우기: DELETE와 POST 둘 다
    s, r = call(app["base"], "DELETE", f"/api/label?b={REL_DIR}&item_id=1")
    assert s == 200 and r["deleted"] == 1
    assert [x["item_id"] for x in rows(path)[1]] == ["2"]
    s, r = call(app["base"], "POST", "/api/label/delete", {"bundle": REL_DIR, "item_id": "2"})
    assert s == 200 and r["deleted"] == 1 and rows(path)[1] == []
    assert state(app)["labels"] == {}


def test_old_queue_body_without_bundle_goes_to_direct(app):
    s, r = call(app["base"], "POST", "/api/label", {"item_id": "5", "label": "d", "tag": ["홍보"], "why": "옛 화면"})
    assert s == 200 and rows(app["labels"])[1][0]["review_kind"] == ""


def test_review_kind_recorded_and_adjudicate_sticks(app):
    post(app, REL_ADJ, {"item_id": "1", "label": "k", "keyword_ids": ["alpha", "beta"], "why": "모델이유오퍼스"})
    post(app, REL_AUD, {"item_id": "4", "label": "k", "keyword_ids": ["alpha"], "why": ""})
    by = {r["item_id"]: r for r in rows(app["labels"])[1]}
    assert by["1"]["review_kind"] == "adjudicate" and by["4"]["review_kind"] == "audit"
    assert by["4"]["why"] == "" and by["1"]["stratum"] == STRATA[1]
    # 모델 답을 본 라벨은 직접 라벨 묶음에서 고쳐도 adjudicate로 남는다
    post(app, REL_DIR, {"item_id": "1", "label": "d", "tag": ["홍보"], "why": "고침"})
    by = {r["item_id"]: r for r in rows(app["labels"])[1]}
    assert by["1"]["review_kind"] == "adjudicate" and by["1"]["label"] == "d" and len(by) == 2
    # 가린 채 라벨을 직접 라벨 묶음에서 고치면 빈칸(둘 다 모델 답을 안 본 사람 라벨)
    post(app, REL_DIR, {"item_id": "4", "label": "d", "tag": ["홍보"], "why": "고침"})
    assert {r["item_id"]: r for r in rows(app["labels"])[1]}["4"]["review_kind"] == ""


def test_audit_why_optional_adjudicate_required(app):
    s, _ = post(app, REL_AUD, {"item_id": "5", "label": "d", "tag": ["홍보"], "unsure": True})
    assert s == 200 and rows(app["labels"])[1][0]["why"] == "?"
    s, r = post(app, REL_ADJ, {"item_id": "2", "label": "d", "tag": ["홍보"], "why": " "})
    assert s == 400 and "이유" in r["error"]
    s, r = post(app, REL_ADJ, {"item_id": "4", "label": "k", "keyword_ids": ["alpha"], "why": "x"})
    assert s == 400 and "목록에 없는" in r["error"]  # 다른 묶음의 글


def test_existing_human_rows_preserved_and_counted_done(app):
    """review_kind 열이 없는 옛 파일: 기존 줄 값은 그대로, 새 열은 빈칸. 이미 직접 단 글은 묶음에서 끝남."""
    path = app["labels"]
    old = [dict.fromkeys(OLD_COLUMNS, "") | {"item_id": "3", "label": "k", "keyword_ids": "alpha", "split": "dev",
                                              "why": "사용자, \"따옴표\" 라벨", "stratum": "random"},
           dict.fromkeys(OLD_COLUMNS, "") | {"item_id": "4", "label": "d", "tag": "본문이상;홍보", "split": "dev",
                                              "why": "수집 이상 ?"}]
    write_csv(path, old, OLD_COLUMNS)
    home = {b["key"]: b for b in call(app["base"], "GET", "/api/home")[1]["bundles"]}
    assert home[REL_ADJ]["done"] == 1 and home[REL_AUD]["done"] == 1 and home[REL_DIR]["done"] == 2
    assert state(app, REL_ADJ)["labels"]["3"]["why"] == "사용자, \"따옴표\" 라벨"
    post(app, REL_ADJ, {"item_id": "1", "label": "k", "keyword_ids": ["alpha"], "why": "새 줄"})
    fields, rs = rows(path)
    assert fields == LABEL_COLUMNS and len(rs) == 3
    for o, r in zip(old, rs[:2], strict=True):
        assert {k: r[k] for k in OLD_COLUMNS} == o and r["review_kind"] == ""
    assert rs[2]["review_kind"] == "adjudicate"


def test_edit_keeps_other_rows_and_extra_columns(app):
    path = app["labels"]
    other = dict.fromkeys(LABEL_COLUMNS, "") | {"item_id": "1", "label": "d", "split": "test", "why": "test 줄"}
    judge = dict.fromkeys(LABEL_COLUMNS, "") | {"item_id": "1", "label": "k", "split": "dev", "why": "심판",
                                                "labeler": "llm"}
    write_csv(path, [other, judge], LABEL_COLUMNS + ["labeler"])
    post(app, REL_DIR, {"item_id": "1", "label": "k", "keyword_ids": ["alpha"], "why": "사람"})
    post(app, REL_ADJ, {"item_id": "1", "label": "k", "keyword_ids": ["beta"], "why": "고침"})
    fields, rs = rows(path)
    assert fields[-1] == "labeler" and len(rs) == 3
    assert [r["why"] for r in rs] == ["test 줄", "심판", "고침"]
    call(app["base"], "DELETE", f"/api/label?b={REL_DIR}&item_id=1")
    assert [r["why"] for r in rows(path)[1]] == ["test 줄", "심판"]


@pytest.mark.parametrize("body,msg", [
    ({"item_id": "99", "label": "k", "keyword_ids": ["alpha"], "why": "x"}, "목록에 없는"),
    ({"item_id": "1", "label": "x", "why": "x"}, "label은"),
    ({"item_id": "1", "label": "k", "keyword_ids": [], "why": "x"}, "키워드 1개"),
    ({"item_id": "1", "label": "k", "keyword_ids": ["gamma"], "why": "x"}, "없는 키워드"),
    ({"item_id": "1", "label": "k", "keyword_ids": ["alpha"], "tag": ["홍보"], "why": "x"}, "본문이상만"),
    ({"item_id": "1", "label": "d", "tag": [], "why": "x"}, "제외 유형 1개"),
    ({"item_id": "1", "label": "d", "tag": ["본문이상"], "why": "x"}, "제외 유형 1개"),
    ({"item_id": "1", "label": "d", "tag": ["없음"], "why": "x"}, "없는 tag"),
    ({"item_id": "1", "label": "d", "tag": ["홍보"], "keyword_ids": ["alpha"], "why": "x"}, "키워드를 붙이지"),
    ({"item_id": "1", "label": "d", "tag": ["홍보"], "why": "  ? "}, "이유"),
    ({"item_id": "1", "label": "d", "tag": ["홍보"]}, "이유"),
])
def test_validation_errors(app, body, msg):
    s, r = post(app, REL_DIR, body)
    assert s == 400 and not r["ok"] and msg in r["error"]
    assert not app["labels"].exists()


def test_rejects_non_json_post(app):
    s, r = call(app["base"], "POST", "/api/label", {"item_id": "1"}, ctype="text/plain")
    assert s == 400 and "application/json" in r["error"]


def test_why_is_one_line(app):
    post(app, REL_DIR, {"item_id": "3", "label": "k", "keyword_ids": ["alpha"], "why": "첫 줄\n둘째, 줄 "})
    assert rows(app["labels"])[1][0]["why"] == "첫 줄 둘째, 줄"


# ---------- 묶기 저장 ----------
def test_pair_save_edit_delete(app):
    path = app["pairs"]
    s, r = post(app, PAIR_ADJ, {"pair_id": PAIR_IDS[0], "label": "s", "tags": ["한영교차"], "why": "같은 출시"})
    assert s == 200 and not r["replaced"] and r["label"]["tags"] == ["한영교차"]
    s, _ = post(app, PAIR_AUD, {"pair_id": PAIR_IDS[1], "label": "d", "tags": [], "why": "", "unsure": True})
    assert s == 200
    fields, rs = rows(path)
    assert fields == label_web.PAIR_COLUMNS
    a, b = rs
    assert (a["pair_id"], a["week"], a["a"], a["b"]) == (PAIR_IDS[0], "2026-W45", "it:1", "it:2")
    assert (a["label"], a["tags"], a["why"], a["labeler"], a["criteria"], a["split"], a["review_kind"]) == (
        "s", "한영교차", "같은 출시", "user", "v1", "dev", "adjudicate")
    assert (b["label"], b["why"], b["tags"], b["review_kind"]) == ("d", "?", "", "audit")
    assert a["labeled_at"].startswith("20")
    st = state(app, PAIR_ADJ)
    assert st["labels"][PAIR_IDS[0]] == {"label": "s", "tags": ["한영교차"], "why": "같은 출시",
                                         "labeled_at": a["labeled_at"]}
    # 수정은 줄 교체
    s, r = post(app, PAIR_ADJ, {"pair_id": PAIR_IDS[0], "label": "d", "tags": ["후속", "한영교차"],
                                "why": "3: 다른 주체\n조치", "unsure": True})
    assert s == 200 and r["replaced"]
    rs = rows(path)[1]
    assert len(rs) == 2 and rs[0]["tags"] == "후속;한영교차" and rs[0]["why"] == "3: 다른 주체 조치 ?"
    home = {b["key"]: b for b in call(app["base"], "GET", "/api/home")[1]["bundles"]}
    assert home[PAIR_ADJ]["done"] == 1 and home[PAIR_AUD]["done"] == 1
    s, r = call(app["base"], "POST", "/api/label/delete", {"bundle": PAIR_ADJ, "pair_id": PAIR_IDS[0]})
    assert s == 200 and r["deleted"] == 1 and [x["pair_id"] for x in rows(path)[1]] == [PAIR_IDS[1]]


@pytest.mark.parametrize("bundle,body,msg", [
    (PAIR_ADJ, {"pair_id": "nope", "label": "s", "why": "x"}, "목록에 없는 쌍"),
    (PAIR_ADJ, {"pair_id": PAIR_IDS[1], "label": "s", "why": "x"}, "목록에 없는 쌍"),  # audit 쌍
    (PAIR_ADJ, {"pair_id": PAIR_IDS[0], "label": "k", "why": "x"}, "s 또는 d"),
    (PAIR_ADJ, {"pair_id": PAIR_IDS[0], "label": "s", "tags": ["없는것"], "why": "x"}, "없는 tag"),
    (PAIR_ADJ, {"pair_id": PAIR_IDS[0], "label": "s", "tags": "후속", "why": "x"}, "목록"),
    (PAIR_ADJ, {"pair_id": PAIR_IDS[0], "label": "s", "why": " ? "}, "이유"),
])
def test_pair_validation(app, bundle, body, msg):
    s, r = post(app, bundle, body)
    assert s == 400 and msg in r["error"]
    assert not app["pairs"].exists()


# ---------- CLI·채점과 같은 파일 ----------
def test_cli_and_score_read_web_csv(app, tmp_path):
    path = app["labels"]
    post(app, REL_DIR, {"item_id": "1", "label": "k", "keyword_ids": ["alpha"], "why": "a"})
    post(app, REL_AUD, {"item_id": "5", "label": "d", "tag": ["홍보"]})
    post(app, REL_ADJ, {"item_id": "1", "label": "d", "tag": ["홍보"], "why": "고침"})
    # CLI는 웹이 쓴 건을 끝난 것으로 본다
    assert {r["item_id"] for r in label.read_labels(path) if label._is_done_row(r, "dev")} == {"1", "5"}
    labels = score_relevance.load_labels(path, "dev")
    assert {r["item_id"]: r["label"] for r in labels} == {"1": "d", "5": "d"}
    res = score_relevance.score(labels, score_relevance.load_snapshot(app["snap"]))
    assert res["n"] == 2 and res["labels"]["d"] == 2
    out = io.StringIO()
    assert score_relevance.main(["--labels", str(path), "--snapshot", str(app["snap"]),
                                 "--out", str(tmp_path / "r.md")], out=out) == 0
    assert (tmp_path / "r.md").exists() and "사람 라벨 2건" in out.getvalue()


@pytest.mark.parametrize("fields", [LABEL_COLUMNS, OLD_COLUMNS])
def test_cli_append_follows_existing_header(tmp_path, fields):
    """CLI가 붙이는 줄은 이미 있는 파일의 열 순서를 따른다(review_kind 있는 파일·없는 옛 파일 둘 다)."""
    path = tmp_path / "relevance_v1.csv"
    write_csv(path, [dict.fromkeys(fields, "") | {"item_id": "9", "label": "d", "split": "dev", "why": "옛"}], fields)
    label.append_label(path, dict.fromkeys(LABEL_COLUMNS, "") | {"item_id": "10", "label": "k", "split": "dev",
                                                                   "why": "새", "stratum": "random"})
    got_fields, rs = rows(path)
    assert got_fields == fields and None not in rs[1]
    assert (rs[1]["item_id"], rs[1]["label"], rs[1]["why"], rs[1]["stratum"]) == ("10", "k", "새", "random")
    assert [r["item_id"] for r in score_relevance.load_labels(path, "dev")] == ["9", "10"]
