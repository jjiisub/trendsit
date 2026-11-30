"""기말 레인 C(묶기 고도화): auto 구간 decide 경로, 역할 나눔, cannot-link 문턱, 벤치 도구. 네트워크 없음."""

from __future__ import annotations

from tests.conftest import brief_cfg_before_lane_c
from trendsit.brief.aliases import AliasTable
from trendsit.brief.cluster import Pair, agglomerate, assign_route, build_pairs, decide_input, run_decides
from trendsit.brief.evidence import EvidenceItem, Member
from trendsit.core import config
from trendsit.core.artifacts_brief import DecideAnswer

CFG = config.load("brief.yaml")  # 저장소 설정(2026-11-30 레인 C 채택값)
BEFORE = brief_cfg_before_lane_c(CFG)  # 레인 C 전 설정(자동 병합, 60 상한, decide만). 개별 옵션 테스트의 바탕


def m(key: str, site: str = "aitimes", channel: str = "text", day: str = "2026-11-10") -> Member:
    it = EvidenceItem(f"{key}#q1", key, channel, "quote", "x", {})
    return Member(key, channel, key, "", "요약", "high", [], [], {"site": site, "date": day}, [it])


def cfg_with(**cluster):
    """레인 C 전 설정(BEFORE)에 옵션 하나씩만 켠 사본: 옵션별 효과를 따로 본다."""
    dec = cluster.pop("decide", {})
    c = BEFORE.cluster.model_copy(update={**cluster, "decide": BEFORE.cluster.decide.model_copy(update=dec)})
    return BEFORE.model_copy(update={"cluster": c})


def pair(a: Member, b: Member, sim: float, cfg) -> Pair:
    p = Pair(a.key, b.key, sim, a.channel != b.channel)
    assign_route(p, a, b, cfg)
    return p


def test_before_lane_c_keeps_auto_merge():
    p = pair(m("it:1"), m("it:2"), 0.85, BEFORE)
    assert (p.route, p.via) == ("auto", "")


def test_auto_route_all_sends_auto_band_to_decide_but_keeps_near_dup():
    cfg = cfg_with(auto_route="all", near_dup=0.93)
    assert (pair(m("it:1"), m("it:2", "geeknews"), 0.85, cfg).route, pair(m("it:1"), m("it:2"), 0.85, cfg).via) == (
        "decide", "auto")
    assert pair(m("it:1"), m("it:2"), 0.95, cfg).route == "auto"
    assert pair(m("it:1"), m("it:2"), 0.70, cfg).via == "border"  # border 구간은 그대로


def test_auto_route_same_source_only_same_site():
    cfg = cfg_with(auto_route="same_source")
    assert pair(m("it:1"), m("it:2"), 0.85, cfg).route == "decide"
    assert pair(m("it:1"), m("it:2", "geeknews"), 0.85, cfg).route == "auto"


def test_build_pairs_uses_assign_route():
    ms = {k.key: k for k in (m("it:1"), m("it:2"))}
    vecs = {"it:1": [1.0, 0.0], "it:2": [1.0, 0.0]}
    assert build_pairs(ms, vecs, AliasTable([]), BEFORE)[0][0].route == "auto"
    p = build_pairs(ms, vecs, AliasTable([]), cfg_with(auto_route="all"))[0][0]
    assert (p.route, p.via) == ("decide", "auto")  # near_dup 기본 1.01: 유사도 1.0도 decide


def test_auto_decider_only_for_auto_band_and_gets_dates():
    a, b, c = m("it:1"), m("it:2"), m("it:3", day="2026-11-12")
    ms = {x.key: x for x in (a, b, c)}
    cfg = cfg_with(auto_route="all")
    pairs = [pair(a, b, 0.85, cfg), pair(a, c, 0.70, cfg)]
    seen: dict[str, list[tuple[str, str, str]]] = {"main": [], "auto": []}

    def mk(name: str):
        def f(inp):
            seen[name].append((inp.a.id, inp.b.id, inp.a.text))
            return DecideAnswer(reason="r", same=False, confidence=0.9, log="l"), None
        return f

    calls, capped = run_decides(pairs, ms, mk("main"), 60, auto_decider=mk("auto"), auto_with_date=True)
    assert calls == 2 and capped == 0
    assert [x[:2] for x in seen["auto"]] == [("it:1", "it:2")] and [x[:2] for x in seen["main"]] == [("it:1", "it:3")]
    assert seen["auto"][0][2].startswith("날짜: 2026-11-10\n매체: aitimes")
    assert not seen["main"][0][2].startswith("날짜")
    # 다르다고 판정한 auto 구간 쌍은 묶지 않는다
    clusters, _ = agglomerate(ms, pairs, {(p.a, p.b): p.sim for p in pairs} | {(p.b, p.a): p.sim for p in pairs}
                              | {("it:2", "it:3"): 0.1, ("it:3", "it:2"): 0.1}, cfg)
    assert sorted(sorted(x.members) for x in clusters) == [["it:1"], ["it:2"], ["it:3"]]


def test_decide_input_default_has_no_date():
    inp = decide_input(Pair("it:1", "it:2", 0.7, False), {"it:1": m("it:1"), "it:2": m("it:2")})
    assert inp.a.text.startswith("요약:")


def test_cannot_min_confidence():
    a, b, c = m("it:1"), m("it:2"), m("it:3")
    ms = {x.key: x for x in (a, b, c)}
    sims = {("it:1", "it:2"): 0.9, ("it:1", "it:3"): 0.9, ("it:2", "it:3"): 0.7}
    sims |= {(y, x): s for (x, y), s in sims.items()}

    def build(cfg):
        ps = [pair(a, b, 0.9, cfg), pair(a, c, 0.9, cfg), pair(b, c, 0.7, cfg)]
        ps[2].decided, ps[2].same, ps[2].confidence = True, False, 0.65
        return ps

    base, _ = agglomerate(ms, build(BEFORE), sims, BEFORE)  # 0.65 ≥ min_confidence 0.6 → cannot-link
    assert max(len(x.members) for x in base) == 2
    loose = cfg_with(decide={"cannot_min_confidence": 0.7})
    merged, _ = agglomerate(ms, build(loose), sims, loose)  # 0.65 < 0.7 → cannot-link 아님
    assert max(len(x.members) for x in merged) == 3


def test_decide_event_role_loads():
    from trendsit.core.role import lint_body, load_role

    role = load_role("decide_event", config.load("models.yaml"))
    assert role.name == "decide_event" and not lint_body("roles/decide_event.md", role.body)


# ---------- 벤치 도구 ----------
def test_bench_name_conflict_and_variant_parse():
    from eval import cluster_bench as cb

    assert cb.name_conflict({"gpt6.1sol"}, {"gpt6luna", "gpt6.2sol"}) == ["gpt6.1sol≠gpt6.2sol"]
    assert cb.name_conflict({"gpt6.1sol", "gpt6.2sol"}, {"gpt6.2sol"}) == []  # 같은 줄기를 함께 언급
    v = cb.parse_variant("K5+cap=60+cannot_conf=0.7+auto_route=same_source")
    assert (v.cap, v.cannot_conf, v.auto_route, v.decider_auto) == (60, 0.7, "same_source", "qwen:decide_event")
    assert cb.parse_variant("K1_haiku+cap=None").cap is None


def test_bench_score_and_metrics(tmp_path):
    from eval import cluster_bench as cb

    lab = tmp_path / "labels.csv"
    lab.write_text("id,majority\nw__a__b,s\nw__a__c,d\nw__b__c,?\n", encoding="utf-8")
    labels = cb.load_labels(lab, "majority")
    assert labels == {"w__a__b": "s", "w__a__c": "d"}
    sample = [{"pair_id": "w__a__b", "week": "w", "a": {"id": "a"}, "b": {"id": "b"}, "stratum": "judge", "sim": 0.7},
              {"pair_id": "w__a__c", "week": "w", "a": {"id": "a"}, "b": {"id": "c"}, "stratum": "auto", "sim": 0.9}]
    run = cb.WeekRun({"a": 0, "b": 0, "c": 0}, {}, 0, 0, 0, 0, 0, 0)
    sc = cb.score(sample, labels, {"w": run})
    assert sc["prf"][:2] == (0.5, 1.0) and sc["counts"]["fp"] == 1
    assert cb.weighted_prf(sc["rows"], {"auto": 3.0, "judge": 1.0})[0] == 0.25
    lo, hi = cb.wilson(9, 10)
    assert 0.55 < lo < 0.6 and 0.98 < hi < 0.99


# ---------- 후속 2: border 쌍의 같은 사건 지시문 범위(K6·K7), 장부 키 고르기 ----------
def test_uses_auto_role_scopes():
    from trendsit.brief.cluster import uses_auto_role

    ko1, ko2, en, vid = m("it:1"), m("it:2", "geeknews"), m("it:3", "simonw"), m("vd:A", "techbridge", "video")
    en.title = "Introducing X"
    ko1.title, ko2.title, vid.title = "엑스 공개", "엑스 출시", "엑스 영상"

    def p(a, b, via):
        return Pair(a.key, b.key, 0.7, a.channel != b.channel, route="decide", via=via)

    assert uses_auto_role(p(ko1, ko2, "auto"), ko1, ko2)  # auto 구간은 항상
    assert not uses_auto_role(p(ko1, ko2, "border"), ko1, ko2)  # 기본 none
    assert not uses_auto_role(p(ko1, ko2, "border"), ko1, ko2, "same_source")  # 매체 다름
    assert uses_auto_role(p(ko1, ko2, "border"), ko1, ko2, "same_form")
    assert not uses_auto_role(p(ko1, en, "border"), ko1, en, "same_form")  # 한영 교차는 기존 지시문
    assert not uses_auto_role(p(ko1, vid, "border"), ko1, vid, "same_form")  # 글↔영상 교차
    assert uses_auto_role(p(ko1, en, "border"), ko1, en, "all")
    assert not uses_auto_role(p(ko1, ko2, "name"), ko1, ko2, "same_form")
    assert uses_auto_role(p(ko1, ko2, "name"), ko1, ko2, "same_form", with_name=True)


def test_run_decides_border_scope_routes_to_auto_decider():
    a, b = m("it:1"), m("it:2")
    a.title, b.title = "가", "나"
    ms = {a.key: a, b.key: b}
    pr = Pair(a.key, b.key, 0.7, False, route="decide", via="border")
    used = []

    def mk(name):
        def f(inp):
            used.append((name, inp.a.text.startswith("날짜")))
            return DecideAnswer(reason="r", same=False, confidence=0.9, log="l"), None
        return f

    run_decides([pr], ms, mk("main"), 60, auto_decider=mk("auto"), auto_with_date=True, border_scope="same_form")
    assert used == [("auto", True)]


def test_decide_event_v2_role_loads_and_config_accepts_it():
    from trendsit.core.role import lint_body, load_role

    role = load_role("decide_event_v2", config.load("models.yaml"))
    assert not lint_body("roles/decide_event_v2.md", role.body)
    c = cfg_with(decide={"auto_role": "decide_event_v2", "auto_role_border": "same_form", "auto_role_name": True})
    assert c.cluster.decide.auto_role == "decide_event_v2"
    # 코드 기본값은 이전 동작(설정 파일에서 빼면 이전 동작)
    from trendsit.core.config_brief import ClusterCfg, DecideCfg

    assert (DecideCfg.model_fields["auto_role"].default, DecideCfg.model_fields["auto_role_border"].default,
            DecideCfg.model_fields["auto_role_name"].default, DecideCfg.model_fields["role"].default) == (
        None, "none", False, "decide")
    assert ClusterCfg.model_fields["auto_route"].default == "auto"


def test_pick_key_weighted_policy():
    from eval.cluster_bench import pick_key

    pol = {"mode": "weighted", "weights": {"main": 1, "temp": 4}, "caps": {"main": 5.0, "temp": 8.0},
           "since": {"main_usd": 3.0, "temp_usd": 0.0}}
    assert pick_key({"main_usd": 3.0, "temp_usd": 0.0, "policy": pol}) == "temp"  # 동률이면 임시 키
    assert pick_key({"main_usd": 3.0, "temp_usd": 0.5, "policy": pol}) == "main"  # 0/1 < 0.5/4
    assert pick_key({"main_usd": 3.2, "temp_usd": 0.5, "policy": pol}) == "temp"  # 0.2/1 > 0.5/4
    assert pick_key({"main_usd": 5.0, "temp_usd": 0.5, "policy": pol}) == "temp"  # 주 키 상한
    assert pick_key({"main_usd": 5.0, "temp_usd": 8.0, "policy": pol}) is None
    assert pick_key({"main_usd": 1.0, "temp_usd": 0.0}) == "main"  # policy 없음: 주 키 먼저


# ---------- 저장소 설정(2026-11-30 레인 C 채택: K7n·v2)에서의 동작 ----------
def test_repo_config_has_lane_c_adopted_values():
    c, d = CFG.cluster, CFG.cluster.decide
    assert (c.auto_route, c.near_dup) == ("all", 1.01)
    assert (d.max_calls_per_week, d.role, d.auto_role, d.auto_role_border, d.auto_role_name) == (
        300, "decide", "decide_event_v2", "same_form", True)


def test_repo_config_routes_pairs_to_roles():
    """auto 구간·같은 형식 border·같은 형식 이름 공유 쌍 → decide_event_v2(날짜 입력), 교차 쌍 → decide. 묶음은 판정대로."""
    ko1, ko2, ko3 = m("it:1"), m("it:2", "geeknews"), m("it:3")
    en = m("it:4", "simonw")
    vid = m("vd:A", "techbridge", "video")
    ko1.title, ko2.title, ko3.title, en.title, vid.title = "가 공개", "가 출시", "나 공개", "Introducing A", "가 영상"
    for x in (ko1, ko2, ko3, en, vid):
        x.entities = ["Alpha 2"]  # 구체 이름 공유(이름 공유 경로용)
    ms = {x.key: x for x in (ko1, ko2, ko3, en, vid)}
    names = {"alpha2"}

    def pr(a, b, sim):
        p = Pair(a.key, b.key, sim, a.channel != b.channel, specific_names=sorted(names), shared_names=sorted(names))
        assign_route(p, a, b, CFG)
        return p

    pairs = [pr(ko1, ko2, 0.85), pr(ko1, ko3, 0.70), pr(ko1, en, 0.70), pr(ko2, ko3, 0.60), pr(ko1, vid, 0.60)]
    assert [(p.route, p.via) for p in pairs] == [("decide", "auto"), ("decide", "border"), ("decide", "border"),
                                                  ("decide", "name"), ("decide", "name")]
    seen: dict[str, list[tuple[str, str]]] = {"decide": [], "decide_event_v2": []}

    def mk(name):
        def f(inp):
            seen[name].append((inp.a.id, inp.b.id))
            assert inp.a.text.startswith("날짜") == (name == "decide_event_v2")
            return DecideAnswer(reason="r", same=False, confidence=0.9, log="l"), None
        return f

    d = CFG.cluster.decide
    calls, capped = run_decides(pairs, ms, mk("decide"), d.max_calls_per_week,
                                with_date=d.role.startswith("decide_event"), auto_decider=mk("decide_event_v2"),
                                auto_with_date=d.auto_role.startswith("decide_event"),
                                border_scope=d.auto_role_border, with_name=d.auto_role_name)
    assert (calls, capped) == (5, 0)
    assert sorted(seen["decide_event_v2"]) == [("it:1", "it:2"), ("it:1", "it:3"), ("it:2", "it:3")]
    assert sorted(seen["decide"]) == [("it:1", "it:4"), ("it:1", "vd:A")]  # 한영 교차, 글↔영상 교차
    sims = {(p.a, p.b): p.sim for p in pairs}
    sims |= {(b, a): s for (a, b), s in sims.items()}
    sims |= {(a, b): 0.1 for a in ms for b in ms if a != b and (a, b) not in sims}
    clusters, _ = agglomerate(ms, pairs, sims, CFG)  # 0.85 쌍도 판정이 다르다면 묶지 않는다(자동 병합 없음)
    assert all(len(x.members) == 1 for x in clusters)


def test_repo_config_cap_300():
    ms = {f"it:{i}": m(f"it:{i}") for i in range(302)}
    pairs = [Pair("it:0", f"it:{i}", 0.70, False, route="decide", via="border") for i in range(1, 302)]
    n = []

    def f(inp):
        n.append(1)
        return DecideAnswer(reason="r", same=False, confidence=0.9, log="l"), None

    d = CFG.cluster.decide
    calls, capped = run_decides(pairs, ms, f, d.max_calls_per_week, auto_decider=f, border_scope=d.auto_role_border)
    assert (calls, capped, len(n)) == (300, 1, 300)
