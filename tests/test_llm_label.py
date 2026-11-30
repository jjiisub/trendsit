"""평가셋 LLM 라벨러(eval/llm_label.py, llm_clients.py, consensus.py, build_gold.py). 가짜 클라이언트만 쓴다(네트워크 없음)."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest

from eval import build_gold, consensus, llm_label
from eval.llm_clients import AnthropicClient, ClientError, OpenRouterClient, Reply, anthropic_cost
from eval.llm_label import ModelSpec, Runner, Spend, relevance_mode, same_event_mode, with_backoff
from eval.relevance_common import CRITERIA, _rows, _section

OK_K = {"why": "2: 에이전트 설계", "label": "k", "keyword_ids": ["agent"], "tag": [], "unsure": False}
OK_D = {"why": "4: 지역 기사", "label": "d", "keyword_ids": [], "tag": ["지역소식"], "unsure": False}


class FakeClient:
    """replies: id → 응답 목록(차례로 꺼냄) 또는 함수. 응답은 dict(JSON으로), str(그대로), ClientError(던짐)."""

    def __init__(self, replies, cost: float = 0.01):
        self.replies, self.cost, self.calls = replies, cost, []

    def call(self, system: str, user: str, schema: dict) -> Reply:
        m = re.search(r"제목: (\S+)", user)
        key = m.group(1) if m else user
        self.calls.append(key)
        r = self.replies(key) if callable(self.replies) else self.replies[key].pop(0)
        if isinstance(r, ClientError):
            raise r
        return Reply(text=r if isinstance(r, str) else json.dumps(r, ensure_ascii=False), tokens_in=100,
                     tokens_out=10, cost_usd=self.cost)


def item(i: str, **extra) -> dict:
    return {"id": i, "source": "aitimes", "channel": "text", "title": i, "url": f"https://x/{i}",
            "published_at": "2026-11-03T10:00:00+09:00", "text_head": f"본문 {i}", "summary_feed": "", **extra}


SPEC_A = ModelSpec("a", "vendor/a", "openrouter")
SPEC_B = ModelSpec("b", "vendor/b", "anthropic")


def make_runner(tmp_path: Path, clients: dict, specs=(SPEC_A,), cap: float = 8.0, workers: int = 1) -> Runner:
    return Runner(relevance_mode(), "dev", list(specs), clients, out_dir=tmp_path,
                  spend=Spend(tmp_path / "_spend.json", cap), workers=workers, sleep=lambda s: None,
                  log=lambda s: None)


def rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# ---------- 이어 하기 ----------
def test_resume_skips_done_and_retries_errors(tmp_path):
    items = {i: item(i) for i in ("x1", "x2", "x3")}
    fake = FakeClient({"x1": [OK_K], "x2": [ClientError("fatal", "HTTP 400: bad")], "x3": [OK_D]})
    r1 = make_runner(tmp_path, {"a": fake})
    st = r1.run(list(items), items)
    assert st["ok"] == 2 and st["error"] == 1
    out = rows(tmp_path / "relevance_dev__a.csv")
    assert [r["label"] for r in out] == ["k", "", "d"]
    assert out[1]["why"].startswith("오류 fatal")
    assert set(out[0]) == set(llm_label.OUT_COLUMNS)
    assert out[0]["prompt_hash"] == relevance_mode().prompt_hash and out[0]["model"] == "vendor/a"

    fake2 = FakeClient({"x2": [OK_D]})
    r2 = make_runner(tmp_path, {"a": fake2})
    st2 = r2.run(list(items), items)
    assert fake2.calls == ["x2"]  # x1·x3은 같은 (id, model, prompt_hash)라 건너뜀
    assert st2["ok"] == 1


def test_resume_reruns_when_prompt_hash_changes(tmp_path):
    items = {"x1": item("x1")}
    make_runner(tmp_path, {"a": FakeClient({"x1": [OK_K]})}).run(["x1"], items)
    r = make_runner(tmp_path, {"a": FakeClient({"x1": [OK_K]})})
    r.mode.template_version = "2"
    assert r.done("a", "vendor/a") == set()


# ---------- 검증 실패 ----------
def test_validation_failure_retries_once_then_error(tmp_path):
    bad_k = {**OK_K, "keyword_ids": []}  # k인데 키워드 없음
    items = {i: item(i) for i in ("y1", "y2")}
    fake = FakeClient({"y1": ["{깨진 json", OK_K], "y2": [bad_k, {**OK_D, "tag": []}]})
    st = make_runner(tmp_path, {"a": fake}).run(list(items), items)
    assert fake.calls == ["y1", "y1", "y2", "y2"]
    assert st == {"ok": 1, "error": 1, "skipped": 0, "stopped": False}
    out = {r["id"]: r for r in rows(tmp_path / "relevance_dev__a.csv")}
    assert out["y1"]["label"] == "k" and out["y1"]["cost_usd"] == "0.020000"  # 두 번 부른 비용
    assert out["y2"]["label"] == "" and "검증 실패" in out["y2"]["why"]
    calls = [json.loads(x) for x in (tmp_path / "_calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [c["attempts"] for c in calls] == [2, 2]


def test_relevance_validator_rules():
    v = relevance_mode().validate
    assert v(OK_K)["keyword_ids"] == "agent"
    assert v({**OK_D, "keyword_ids": ["agent"]})["keyword_ids"] == ""  # d면 키워드 비움
    assert v({**OK_K, "tag": ["본문이상"], "why": "1: 제목으로, 판정 ?"}) == {
        "label": "k", "keyword_ids": "agent", "tag": "본문이상", "why": "1: 제목으로· 판정 ?", "unsure": "1"}
    for bad in ({**OK_K, "tag": ["지역소식"]}, {**OK_D, "tag": []}, {**OK_K, "keyword_ids": ["없는키워드"]},
                {**OK_K, "label": "x"}, {**OK_K, "why": ""}):
        with pytest.raises(ValueError):
            v(bad)


def test_same_event_validator_rules():
    v = same_event_mode().validate
    assert v({"why": "3: 후속", "label": "d", "tag": ["후속"], "unsure": False})["tag"] == "후속"
    with pytest.raises(ValueError):
        v({"why": "x", "label": "s", "tag": ["후속"], "unsure": False})
    with pytest.raises(ValueError):
        v({"why": "x", "label": "d", "tag": ["시험·평가"], "unsure": False})


# ---------- 재시도 ----------
def test_backoff_retries_429_then_succeeds():
    waits, seq = [], [ClientError("retry", "429"), ClientError("retry", "503"), Reply("{}")]

    def fn():
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    assert with_backoff(fn, sleep=waits.append, base=2.0).text == "{}"
    assert len(waits) == 2 and 2 <= waits[0] < 3 and 4 <= waits[1] < 5


def test_backoff_does_not_retry_fatal():
    n = []

    def fn():
        n.append(1)
        raise ClientError("fatal", "400")

    with pytest.raises(ClientError):
        with_backoff(fn, sleep=lambda s: None)
    assert len(n) == 1


def test_openrouter_status_classification():
    def transport(status, data):
        return lambda key, body: (status, data)

    c = OpenRouterClient("m", api_key=lambda: "sk-test", transport=transport(429, {"error": {"code": 429}}))
    with pytest.raises(ClientError) as e:
        c.call("s", "u", {})
    assert e.value.retryable
    c.transport = transport(400, {"error": {"code": 400, "message": "bad schema"}})
    with pytest.raises(ClientError) as e:
        c.call("s", "u", {})
    assert not e.value.retryable
    ok = {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
          "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.003}}
    c.transport = transport(200, ok)
    assert c.call("s", "u", {}).cost_usd == 0.003
    body = c.body("s", "u", {"type": "object"})
    assert body["temperature"] == 0.0 and body["response_format"]["json_schema"]["strict"] is True
    assert "temperature" not in OpenRouterClient("m", temperature=None).body("s", "u", {})


# ---------- 지출 상한 ----------
def test_spend_cap_hard_stop_and_persists(tmp_path):
    items = {f"z{i}": item(f"z{i}") for i in range(10)}
    fake = FakeClient(lambda k: OK_K, cost=0.02)
    r = make_runner(tmp_path, {"a": fake}, cap=0.1)
    st = r.run(list(items), items)
    spent = json.loads((tmp_path / "_spend.json").read_text(encoding="utf-8"))
    assert st["stopped"] and st["skipped"] > 0
    assert spent["openrouter_usd"] <= 0.1 + 1e-9  # 예약(건당 최대 비용) 때문에 상한을 넘지 않는다
    assert len(fake.calls) == round(spent["openrouter_usd"] / 0.02)
    # 다음 실행도 같은 누적에서 이어서 멈춘다
    fake2 = FakeClient(lambda k: OK_K, cost=0.02)
    st2 = make_runner(tmp_path, {"a": fake2}, cap=0.1).run(list(items), items)
    assert st2["stopped"] and fake2.calls == []


def test_spend_cap_ignores_anthropic(tmp_path):
    items = {f"w{i}": item(f"w{i}") for i in range(5)}
    fake = FakeClient(lambda k: OK_K, cost=0.05)
    st = make_runner(tmp_path, {"b": fake}, specs=(SPEC_B,), cap=0.01).run(list(items), items)
    assert st["ok"] == 5 and not st["stopped"]
    spent = json.loads((tmp_path / "_spend.json").read_text(encoding="utf-8"))
    assert spent["anthropic_usd"] == pytest.approx(0.25) and spent["openrouter_usd"] == 0


def test_estimate_printed_after_30(tmp_path):
    items = {f"e{i}": item(f"e{i}") for i in range(40)}
    logs = []
    r = make_runner(tmp_path, {"a": FakeClient(lambda k: OK_K, cost=0.01)})
    r.log = logs.append
    r.run(list(items), items)
    est = [x for x in logs if x.startswith("[예상] 처음 30건")]
    assert len(est) == 1 and "남은 몫 $0.10" in est[0]


# ---------- Claude 키 전환 ----------
def anthropic_ok(text="{}"):
    return {"text": text, "stop_reason": "end_turn", "model": "claude-opus-5-5",
            "usage": {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": 3000,
                      "cache_creation_input_tokens": 0}}


def test_claude_key_switch_on_billing_error():
    secrets = {"claude-api-key-aiclass": "sk-ant-CLASS-SECRET", "claude-api-key": "sk-ant-MINE-SECRET"}
    used, logs = [], []

    def transport(key, kwargs):
        used.append(key)
        if key == "sk-ant-CLASS-SECRET":
            raise ClientError("key", "HTTP 400 잔액·한도")
        return anthropic_ok()

    c = AnthropicClient("claude-opus-5-5", get_key=secrets.get, transport=transport, log=logs.append)
    r1 = c.call("sys", "user", {"type": "object"})
    r2 = c.call("sys", "user", {"type": "object"})
    assert used == ["sk-ant-CLASS-SECRET", "sk-ant-MINE-SECRET", "sk-ant-MINE-SECRET"]
    assert len(logs) == 1 and "claude-api-key-aiclass → claude-api-key" in logs[0]
    assert not any("SECRET" in x for x in logs)
    assert r1.cost_usd == pytest.approx(1000 * 4e-6 + 100 * 20e-6 + 3000 * 0.2e-6) == r2.cost_usd
    assert r1.tokens_in == 4000


def test_claude_all_keys_fail_is_fatal():
    c = AnthropicClient("m", get_key=lambda n: "k", transport=lambda k, kw: (_ for _ in ()).throw(
        ClientError("key", "HTTP 401")), log=lambda s: None)
    with pytest.raises(ClientError) as e:
        c.call("s", "u", {})
    assert e.value.kind == "fatal" and "키 모두 실패" in str(e.value)


def test_claude_request_shape_and_refusal():
    seen = {}

    def transport(key, kwargs):
        seen.update(kwargs)
        return {**anthropic_ok(), "stop_reason": "refusal"}

    c = AnthropicClient("claude-opus-5-5", get_key=lambda n: "k", transport=transport, log=lambda s: None)
    with pytest.raises(ClientError) as e:
        c.call("s", "u", {"type": "object"})
    assert e.value.kind == "fatal" and e.value.cost_usd > 0
    assert seen["output_config"]["effort"] == "low" and seen["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in seen and "thinking" not in seen


def test_anthropic_cost_formula():
    assert anthropic_cost({"input_tokens": 1_000_000}) == pytest.approx(4.0)
    assert anthropic_cost({"output_tokens": 1_000_000}) == pytest.approx(20.0)
    assert anthropic_cost({"cache_read_input_tokens": 1_000_000}) == pytest.approx(0.2)


# ---------- 프롬프트: 숨김 정보·경계 사례 ----------
HIDDEN = {"score_v0": "0.987654", "decision_v0": "drop_SECRET", "reason_v0": "low_similarity_SECRET",
          "keyword_id_v0": "kwv0_SECRET", "card_relevance": "high_SECRET", "card_relevance_reason": "카드이유_SECRET",
          "keyword_status": "pass_SECRET", "keyword_reason": "kr_SECRET", "stratum": "dropped_SECRET"}


def test_relevance_input_hides_filter_and_card():
    text = relevance_mode().render(item("t1", **HIDDEN, text_head="가" * 500))
    for v in HIDDEN.values():
        assert v not in text
    assert "제목: t1" in text and "URL: https://x/t1" in text and "날짜: 2026-11-03" in text
    assert "가" * 300 in text and "가" * 301 not in text


def test_same_event_input_hides_sim_and_judge():
    def doc(i):
        return {"id": i, "source": "s", "title": f"T{i}", "url": "u", "published_at": "2026-11-03T01:00:00+09:00",
                "body": "나" * 400}

    rec = {"pair_id": "2026-W45__it:1__it:2", "week": "2026-W45", "a": doc("it:1"), "b": doc("it:2"),
           "sim": 0.7777, "cluster_same_v0": "same_SECRET", "decide_v0": "diff_SECRET", "route_v0": "judge_SECRET"}
    text = same_event_mode().render(rec)
    for v in ("0.7777", "same_SECRET", "diff_SECRET", "judge_SECRET"):
        assert v not in text
    assert "TIT" not in text and "Tit:1" in text and "Tit:2" in text and "나" * 301 not in text


def test_prompts_have_no_boundary_cases_or_filter_info():
    rel = relevance_mode().system
    sec = _section(CRITERIA.read_text(encoding="utf-8"), r"경계 사례")
    for r in _rows(sec):
        assert r[2] not in rel  # 경계 사례 제목
        assert not re.search(rf"(?<!\d){r[0]}(?!\d)", rel)  # 경계 사례 id
    for word in ("경계 사례", "keyword_pass", "low_similarity", "no_keyword", "rescued", "임베딩 필터"):
        assert word not in rel
    for part in ("## 1. 정의", "## 2. 키워드 표", "2.1 v1 확정 해석", "## 3. 판정 순서", "## 4. drop 유형 tag",
                 "`frontier-release`", "`서비스공지`"):
        assert part in rel
    se = same_event_mode().system
    se_sec = _section(llm_label.SAME_EVENT_CRITERIA.read_text(encoding="utf-8"), r"경계 사례")
    for r in _rows(se_sec):
        if r[0].startswith("2026-W"):
            assert r[1] not in se and r[2] not in se and r[3] not in se and r[4] not in se
    assert "경계 사례" not in se and "판정기" not in se and "## 2. 판정 순서" in se and "`같은배경`" in se


def test_prompt_hash_tracks_prompt():
    m = relevance_mode()
    h = m.prompt_hash
    m.system += " "
    assert m.prompt_hash != h and len(h) == 12


# ---------- 합의 ----------
def write_model_csv(d: Path, mode: str, split: str, slug: str, labels: dict[str, tuple[str, str]]) -> None:
    with (d / f"{mode}_{split}__{slug}.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=llm_label.OUT_COLUMNS)
        w.writeheader()
        for i, (lab, unsure) in labels.items():
            w.writerow({"id": i, "label": lab, "keyword_ids": "agent" if lab == "k" else "",
                        "tag": "" if lab == "k" else "지역소식", "why": f"{slug} {i}", "unsure": unsure,
                        "model": slug, "criteria_version": "v1", "prompt_hash": "h", "cost_usd": "0"})


def write_todo(path: Path, ids: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["order", "item_id"])
        w.writerows([(n, i) for n, i in enumerate(ids, 1)])


def test_consensus_rules(tmp_path):
    ids = ["1", "2", "3", "4", "5", "6"]
    write_todo(tmp_path / "todo.csv", ids)
    # 1 만장 k / 2 갈림 / 3 만장인데 unsure 2표 / 4 gpt 빠짐 / 5 만장 d / 6 사람 직접 라벨
    write_model_csv(tmp_path, "relevance", "dev", "opus",
                    {"1": ("k", "0"), "2": ("k", "0"), "3": ("d", "1"), "4": ("k", "0"), "5": ("d", "0"), "6": ("k", "0")})
    write_model_csv(tmp_path, "relevance", "dev", "gemini",
                    {"1": ("k", "0"), "2": ("d", "0"), "3": ("d", "1"), "4": ("k", "0"), "5": ("d", "0"), "6": ("d", "0")})
    write_model_csv(tmp_path, "relevance", "dev", "gpt",
                    {"1": ("k", "1"), "2": ("k", "0"), "3": ("d", "0"), "5": ("d", "0"), "6": ("k", "0")})
    human = tmp_path / "human.csv"
    human.write_text("item_id,label,keyword_ids,why,tag,split,relabel_of,review_kind\n6,k,agent,사람,,dev,,\n",
                     encoding="utf-8")
    rows_, st = consensus.build("relevance", "dev", ["opus", "gemini", "gpt"], tmp_path / "todo.csv", tmp_path, human)
    by = {r["id"]: r for r in rows_}
    assert by["1"]["votes"] == "opus=k;gemini=k;gpt=k" and by["1"]["unanimous"] == "1" and by["1"]["n_unsure"] == "1"
    assert by["2"]["majority"] == "k" and by["2"]["review_kind"] == "adjudicate"
    assert by["3"]["review_kind"] == "adjudicate"  # unsure 2표
    assert by["4"]["votes"].endswith("gpt=") and by["4"]["unanimous"] == "0" and by["4"]["review_kind"] == "adjudicate"
    assert by["6"]["review_kind"] == ""  # 사람이 이미 단 것
    # 만장일치 후보 1·5 → 최소 30건 규칙으로 전부 audit
    assert by["1"]["review_kind"] == by["5"]["review_kind"] == "audit"
    assert by["2"]["why_gemini"] == "gemini 2" and by["1"]["kw_opus"] == "agent" and by["5"]["tag_gpt"] == "지역소식"
    assert list(rows_[0]) == consensus.columns(["opus", "gemini", "gpt"])
    assert st["human_direct"] == 1 and st["missing"] == 1


def test_audit_pick_balanced_seeded_min30():
    una = {f"k{i}": "k" for i in range(150)} | {f"d{i}": "d" for i in range(50)}
    a = consensus.pick_audit(una)
    assert len(a) == 40  # 200의 20%
    assert sum(x.startswith("k") for x in a) == 20 and sum(x.startswith("d") for x in a) == 20
    assert a == consensus.pick_audit(dict(reversed(list(una.items()))))  # 입력 순서와 무관, seed 고정
    small = {f"k{i}": "k" for i in range(60)} | {f"d{i}": "d" for i in range(5)}
    b = consensus.pick_audit(small)
    assert len(b) == 30 and sum(x.startswith("d") for x in b) == 5  # d가 모자라면 k로 채움
    assert len(consensus.pick_audit({"a": "k", "b": "d"})) == 2


# ---------- gold ----------
def test_fleiss_and_wilson_hand_examples():
    # N=4, n=3: p_k=p_d=0.5 → P_e=0.5, P_bar=(1+1/3+1+1/3)/4=2/3 → κ=1/3
    assert build_gold.fleiss_kappa([["k", "k", "k"], ["k", "k", "d"], ["d", "d", "d"], ["k", "d", "d"]]) == \
        pytest.approx(1 / 3)
    assert build_gold.fleiss_kappa([["k", "k"], ["k", "k"]]) is None
    lo, hi = build_gold.wilson(9, 10)
    assert lo == pytest.approx(0.5958, abs=1e-4) and hi == pytest.approx(0.9821, abs=1e-4)


def test_gold_priority_and_stats(tmp_path):
    cols = consensus.columns(["opus", "gemini", "gpt"])

    def crow(i, votes, kind):
        o, g, p = votes
        c = {"id": i, "votes": f"opus={o};gemini={g};gpt={p}", "unanimous": "1" if o == g == p else "0",
             "n_unsure": "0", "review_kind": kind,
             "majority": max("kd", key=lambda x: (o + g + p).count(x))}
        for s, v in zip(("opus", "gemini", "gpt"), votes, strict=True):
            c.update({f"label_{s}": v, f"kw_{s}": "agent" if v == "k" else "", f"tag_{s}": "" if v == "k" else "기술외",
                      f"why_{s}": f"{s}이유"})
        return c

    cons = [crow("1", "kkk", "audit"), crow("2", "kkk", "audit"), crow("3", "ddd", ""), crow("4", "kdk", "adjudicate"),
            crow("5", "dkd", "adjudicate"), crow("6", "kkk", "")]
    cpath = tmp_path / "c.csv"
    with cpath.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(cons)
    # 사람: 1 audit k(일치), 2 audit d(불일치), 4 adjudicate d, 5 미확인, 9 표본 밖 직접 라벨
    hpath = tmp_path / "h.csv"
    hpath.write_text("item_id,label,keyword_ids,why,tag,split,relabel_of,review_kind\n"
                     "1,k,agent,사람1,,dev,,audit\n2,d,,사람2,기술외,dev,,audit\n4,d,,사람4,홍보·고객사례,dev,,adjudicate\n"
                     "9,k,eval,사람9,,dev,,\n2,k,agent,옛줄,,dev,x,audit\n", encoding="utf-8")
    gold, st = build_gold.build("relevance", "dev", cpath, hpath)
    by = {g["id"]: g for g in gold}
    assert set(by) == {"1", "2", "3", "4", "6", "9"} and st["pending_adjudicate"] == 1  # 5는 빠짐
    assert by["1"]["source"] == "human_audit" and by["2"]["label"] == "d" and by["2"]["why"] == "사람2"
    assert by["4"] == {"id": "4", "label": "d", "keyword_ids": "", "tag": "홍보·고객사례", "why": "사람4",
                       "source": "human_adjudicated", "split": "dev"}
    assert by["3"]["source"] == "llm_unanimous" and by["3"]["tag"] == "기술외" and by["9"]["source"] == "human_direct"
    # 사람 대비(1:k, 2:d, 4:d): opus k,k,k → TP1 FP2 → TPR 1, TNR 0 / gemini k,k,d → TPR 1, TNR 1/2
    pm = st["per_model"]
    assert (pm["opus"]["tpr"], pm["opus"]["tnr"]) == (1.0, 0.0)
    assert (pm["gemini"]["tp"], pm["gemini"]["tn"], pm["gemini"]["fp"]) == (1, 1, 1)
    assert pm["gemini"]["tnr"] == 0.5
    ok, n, (lo, hi) = st["audit"]
    assert (ok, n) == (1, 2) and lo < 0.5 < hi
    # 모델 간: 6건 중 opus-gemini 일치 4(1,2,3,6) → 4/6
    assert st["pairwise"]["opus-gemini"] == (4, 6) and st["pairwise"]["opus-gpt"] == (6, 6)
    text = build_gold.report("relevance", "dev", st)
    assert "Fleiss κ" in text and "1/2 = 50.0%" in text
