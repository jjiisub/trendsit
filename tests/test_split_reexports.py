"""줄 수 상한(B4)으로 나눈 모듈: 나누기 전 모듈의 최상위 이름과 메서드가 원래 경로로 그대로 보인다."""

from __future__ import annotations

import importlib

import pytest

BEFORE = {
    "trendsit.core.config": [
        "ArxivOptions", "Backfill", "BudgetConfig", "ConfigError", "CriteriaInterest", "DeepConfig", "FILES",
        "FilterConfig", "GithubConfig", "HUMAN_LABELERS", "HackerNewsOptions", "Interest", "Keyword", "KeywordsConfig",
        "KindRule", "LinkKindsConfig", "MAX_DEPTH_ALL", "ModelSpec", "ModelsConfig", "NEW_FETCH", "OpsConfig", "PosInt",
        "ProviderPref", "PushOps", "REQUIRED_ALIASES", "ROOT", "ReasoningSpec", "RelevanceV2", "SECRET_FILE",
        "SECRET_NAMES", "SourcesConfig", "Strict", "TextSource", "TrackedRepo", "Trending", "VideoBackfill",
        "VideoSource", "_cross_check", "_errors", "_read_yaml", "check_all", "current_spec", "get_secret",
        "labeler_info", "load", "loc_to_path", "redact_secrets"],
    "trendsit.core.artifacts_text": [
        "ArticleLink", "CheckItem", "Claim", "CollectionPlan", "DropType", "INPUTS", "ItemCardInput", "ItemCardV1",
        "ItemCardV2", "KeywordDef", "KeywordRef", "LinkRef", "NumberFact", "OUTPUTS", "Origin", "OriginQuote",
        "PARTIAL_RULE", "PlanBudget", "PlanInput", "QUOTE_CHARS", "QUOTE_CLIP_RULE", "QUOTE_SCHEMA_MAX", "Quote",
        "Relevance", "RelevanceJudgeInput", "RelevanceVerdict", "RepoCandidate", "RepoQueueItem", "Strict",
        "TextAnalystInput", "TextCandidate", "TextQueueItem", "TrailStep", "Verified", "VideoCandidate", "VideoMode",
        "VideoQueueItem", "clip_quote", "clipped_quotes", "figures", "number_in", "numbers", "page_key", "scaled_in",
        "squash"],
    "trendsit.collect.probe": [
        "BLOCK_SIGNS", "DEADLINE_S", "FULL_MIN_CHARS", "FULL_RATIO", "GUESS_PATHS", "JS_SIGNS", "MAX_FAIL_RATE",
        "MAX_REQUESTS", "ProbeItem", "ProbeResult", "Prober", "_arxiv_categories", "_iso", "_lang", "_ratio", "_slug",
        "_text", "main", "probe", "render"],
    "trendsit.collect.text": [
        "Candidate", "MIN_BODY", "MONTHS", "SourceFailed", "SourceStats", "TEXT_TTL", "TextCollector", "VIDEO_HOSTS",
        "_html_text", "_render", "_struct_dt", "iso_week", "parse_feed", "to_kst"],
    "trendsit.admin.api": [
        "AdminApp", "ApiError", "EXAMPLES", "KEYWORD_ID", "PREVIEW_DAYS", "PROBE_CACHE_MAX", "PROBE_INTERVAL",
        "PROBE_TTL", "SOURCE_ID", "URL_MAX", "_bool", "_json", "_now", "_obj", "_slug", "_text", "_validation"],
}
METHODS = {
    ("trendsit.collect.probe", "Prober"): ["probe", "_arxiv", "_hackernews", "_github_releases", "_youtube", "_feed",
                                            "_page_item", "_fail_rate", "_rates", "_kw"],
    ("trendsit.collect.text", "TextCollector"): ["collect", "_existing_on", "_save_capped", "_collect_arxiv",
                                                 "_collect_hn", "_backfill", "_save"],
    ("trendsit.admin.api", "AdminApp"): ["state", "keywords", "sources", "patch_source", "_options", "probe",
                                         "add_source", "delete_source", "history", "revert"],
}


@pytest.mark.parametrize("module", sorted(BEFORE))
def test_names_still_importable(module):
    mod = importlib.import_module(module)
    assert [n for n in BEFORE[module] if not hasattr(mod, n)] == []


@pytest.mark.parametrize("key", sorted(METHODS))
def test_methods_still_on_class(key):
    cls = getattr(importlib.import_module(key[0]), key[1])
    assert [m for m in METHODS[key] if not callable(getattr(cls, m, None))] == []


def test_reexports_are_same_objects():
    from trendsit.admin import api, api_common
    from trendsit.core import artifacts, artifacts_relevance, artifacts_text, config, config_sources

    assert config.TextSource is config_sources.TextSource
    assert api.ApiError is api_common.ApiError
    assert artifacts_text.RelevanceVerdict is artifacts_relevance.RelevanceVerdict
    assert artifacts.OUTPUTS["RelevanceVerdict"] is artifacts_relevance.RelevanceVerdict
    assert artifacts.INPUTS["RelevanceJudgeInput"] is artifacts_relevance.RelevanceJudgeInput
