"""라벨 웹 화면(eval/label_web.py). 임시 폴더의 가짜 데이터와 127.0.0.1 임시 포트만 쓴다."""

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
               "card_relevance", "card_relevance_reason", "card_fallback", "stratum"]
STRATA = ["random", "dropped", "border", "excluded"]


@pytest.fixture
def app(tmp_path: Path):
    snap = tmp_path / "items.jsonl"
    recs = [rec(i, decision="drop" if i % 2 else "keep", reason="low_similarity", score=0.123456 + i / 1000,
                card="high" if i % 3 == 0 else "") for i in range(1, 6)]
    recs[0]["card_relevance_reason"] = "숨길 카드 이유"
    recs[1]["channel"], recs[1]["text_head"], recs[1]["summary_feed"] = "video", "", "영상 설명 " * 80
    snap.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
    todo = tmp_path / "t.todo.csv"
    with todo.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["order", "item_id", "source", "lang", "title", "url", "stratum"])
        for n, r in enumerate(recs, 1):
            w.writerow([n, r["id"], r["source"], r["lang"], r["title"], r["url"], STRATA[n % 4]])
    crit = tmp_path / "relevance_v1.md"
    crit.write_text(CRITERIA_MD.replace("| `지역소식` |", "| `본문이상` | 앞 300자가 다른 글 | 데이터 |\n| `지역소식` |")
                    .replace("## 2. 키워드 표", "## 1. 정의\n글의 주제가 정의에 해당하면 keep이다. 둘째 문장.\n\n"
                             "### 2.1 확정 해석\n- 해석 하나\n- 해석 둘\n\n## 2. 키워드 표")
                    .replace("## 5. 경계", "## 3. 판정 순서\n1. 첫 질문\n2. 둘째 질문\n\n## 5. 경계"), encoding="utf-8")
    kw = tmp_path / "keywords.yaml"
    kw.write_text(KEYWORDS_YAML, encoding="utf-8")
    labels = tmp_path / "out" / "relevance_v1.csv"
    mode = label_web.RelevanceMode(todo, snap, labels, crit, kw, "dev")
    srv = label_web.make_server(mode, 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield {"base": base, "labels": labels, "snap": snap, "recs": recs, "mode": mode}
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


def rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or []), list(r)


def test_binds_localhost_only():
    assert label_web.HOST == "127.0.0.1"


def test_index_is_self_contained(app):
    status, html = call(app["base"], "GET", "/")
    assert status == 200 and "<script>" in html and "<style>" in html
    assert "http://" not in html and "https://" not in html  # 외부 CDN·웹폰트 없음
    assert "@font-face" not in html


def test_state_hides_scores_decisions_cards_strata(app):
    status, st = call(app["base"], "GET", "/api/state")
    assert status == 200
    raw = json.dumps(st, ensure_ascii=False)
    for k in HIDDEN_KEYS:
        assert f'"{k}"' not in raw, k
    for s in STRATA:
        assert s not in raw, s
    assert "0.12" not in raw and "low_similarity" not in raw and "숨길 카드 이유" not in raw
    assert "keep_" not in raw and '"keep"' not in raw and '"drop"' not in raw and '"high"' not in raw
    item = st["items"][0]
    assert set(item) == {"id", "order", "title", "source", "date", "lang", "body", "body_kind", "url"}
    assert len(st["items"]) == 5 and item["date"] == "2026-11-03"
    video = st["items"][1]
    assert video["body_kind"] == "설명" and len(video["body"]) <= 300 and video["body"].startswith("영상 설명")
    assert [k["id"] for k in st["keywords"]] == ["alpha", "beta"] and st["keywords"][0]["help"] == "알파 글"
    assert st["keywords"][0]["def"] == "알파 정의"
    assert {"tag": "홍보", "def": "홍보 글"} in st["tags"]
    assert st["criteria"]["text"].startswith("# 관련성 라벨 기준 v1")
    summ = st["criteria"]["summary"]
    assert summ["definition"] == "글의 주제가 정의에 해당하면 keep이다."
    assert summ["steps"] == ["첫 질문", "둘째 질문"] and summ["interpretations"] == ["해석 하나", "해석 둘"]


def test_state_after_label_still_hides(app):
    call(app["base"], "POST", "/api/label", {"item_id": "1", "label": "k", "keyword_ids": ["alpha"], "why": "이유"})
    _, st = call(app["base"], "GET", "/api/state")
    raw = json.dumps(st, ensure_ascii=False)
    assert set(st["labels"]["1"]) == {"label", "keyword_ids", "tag", "why", "labeled_at"}
    for k in HIDDEN_KEYS:
        assert f'"{k}"' not in raw
    assert "0.12" not in raw and "low_similarity" not in raw


def test_save_edit_delete_roundtrip(app):
    base, path = app["base"], app["labels"]
    s, r = call(base, "POST", "/api/label", {"item_id": 1, "label": "k", "keyword_ids": ["beta", "alpha"],
                                              "why": "주제가 베타", "unsure": False})
    assert s == 200 and r["ok"] and not r["replaced"]
    s, r = call(base, "POST", "/api/label", {"item_id": "2", "label": "d", "tag": ["홍보"], "why": "홍보 글",
                                              "unsure": True})
    assert s == 200
    fields, rs = rows(path)
    assert fields == LABEL_COLUMNS  # CLI와 같은 열, 같은 순서
    assert [x["item_id"] for x in rs] == ["1", "2"]
    a, b = rs
    assert a["label"] == "k" and a["keyword_ids"] == "beta;alpha" and a["tag"] == "" and a["why"] == "주제가 베타"
    assert b["label"] == "d" and b["tag"] == "홍보" and b["why"] == "홍보 글 ?" and b["keyword_ids"] == ""
    assert a["split"] == "dev" and a["criteria_version"] == "v1" and a["relabel_of"] == ""
    assert a["stratum"] == STRATA[1] and b["stratum"] == STRATA[2]  # 파일에는 남는다(화면에만 가림)
    assert a["decision_v0"] == "drop" and a["score_v0"] == str(app["recs"][0]["score_v0"])
    # 수정: 줄 교체(줄 수 그대로, 순서 유지)
    s, r = call(base, "POST", "/api/label", {"item_id": "1", "label": "d", "tag": ["지역소식"], "why": "지역 기사?",
                                              "bad_body": True})
    assert s == 200 and r["replaced"]
    _, rs = rows(path)
    assert [x["item_id"] for x in rs] == ["1", "2"]
    assert rs[0]["label"] == "d" and rs[0]["tag"] == "본문이상;지역소식" and rs[0]["why"] == "지역 기사 ?"
    assert not path.with_suffix(".csv.tmp").exists()
    # 지우기: DELETE와 POST 둘 다
    s, r = call(base, "DELETE", "/api/label?item_id=1")
    assert s == 200 and r["deleted"] == 1
    assert [x["item_id"] for x in rows(path)[1]] == ["2"]
    s, r = call(base, "POST", "/api/label/delete", {"item_id": "2"})
    assert s == 200 and r["deleted"] == 1 and rows(path)[1] == []
    _, st = call(base, "GET", "/api/state")
    assert st["labels"] == {}


def test_edit_keeps_other_rows_and_extra_columns(app):
    path = app["labels"]
    path.parent.mkdir(parents=True)
    other = dict.fromkeys(LABEL_COLUMNS, "") | {"item_id": "1", "label": "d", "split": "test", "why": "test 줄"}
    judge = dict.fromkeys(LABEL_COLUMNS, "") | {"item_id": "1", "label": "k", "split": "dev", "why": "심판",
                                                "labeler": "llm"}
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LABEL_COLUMNS + ["labeler"])
        w.writeheader()
        w.writerows([other, judge])
    call(app["base"], "POST", "/api/label", {"item_id": "1", "label": "k", "keyword_ids": ["alpha"], "why": "사람"})
    call(app["base"], "POST", "/api/label", {"item_id": "1", "label": "k", "keyword_ids": ["beta"], "why": "고침"})
    fields, rs = rows(path)
    assert fields[-1] == "labeler" and len(rs) == 3
    assert [r["why"] for r in rs] == ["test 줄", "심판", "고침"]
    call(app["base"], "DELETE", "/api/label?item_id=1")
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
    s, r = call(app["base"], "POST", "/api/label", body)
    assert s == 400 and not r["ok"] and msg in r["error"]
    assert not app["labels"].exists()


def test_rejects_non_json_post(app):
    s, r = call(app["base"], "POST", "/api/label", {"item_id": "1"}, ctype="text/plain")
    assert s == 400 and "application/json" in r["error"]


def test_why_is_one_line(app):
    call(app["base"], "POST", "/api/label", {"item_id": "3", "label": "k", "keyword_ids": ["alpha"],
                                             "why": "첫 줄\n둘째, 줄 "})
    assert rows(app["labels"])[1][0]["why"] == "첫 줄 둘째, 줄"


def test_cli_and_score_read_web_csv(app, tmp_path):
    base, path = app["base"], app["labels"]
    call(base, "POST", "/api/label", {"item_id": "1", "label": "k", "keyword_ids": ["alpha"], "why": "a"})
    call(base, "POST", "/api/label", {"item_id": "2", "label": "d", "tag": ["홍보"], "why": "b"})
    call(base, "POST", "/api/label", {"item_id": "1", "label": "d", "tag": ["홍보"], "why": "고침"})
    # CLI는 웹이 쓴 건을 끝난 것으로 본다
    assert app["mode"].cli.done_ids() == {"1", "2"}
    labels = score_relevance.load_labels(path, "dev")
    assert {r["item_id"]: r["label"] for r in labels} == {"1": "d", "2": "d"}
    res = score_relevance.score(labels, score_relevance.load_snapshot(app["snap"]))
    assert res["n"] == 2 and res["labels"]["d"] == 2
    out = io.StringIO()
    assert score_relevance.main(["--labels", str(path), "--snapshot", str(app["snap"]),
                                 "--out", str(tmp_path / "r.md")], out=out) == 0
    assert (tmp_path / "r.md").exists()
    assert label.read_labels(path)[0]["item_id"] == "1"
