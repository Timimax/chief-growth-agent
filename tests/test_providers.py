"""Text providers. No test touches the network: Gemini is faked."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest
from google.genai import errors

from cga.brand import load_brand
from cga.errors import ConfigError, ProviderError
from cga.pipelines.planner import allocate_slots
from cga.providers.text import GeminiTextProvider, SampleTextProvider, render_week_prompt

WEEK = date(2026, 11, 23)


@pytest.fixture
def brand(settings):
    return load_brand(settings.brands_dir, settings.brand)


def draft_json(n: int = 2) -> str:
    posts = []
    for day in range(1, n + 1):
        posts.append({
            "day": day, "pillar": "educational", "topic": "garden soil basics", "keyword": f"WORD{day}",
            "headline": "Messy files cost offers", "subtext": "Name your frames.",
            "hashtags": ["#Soil"],
            "captions": [{"platform": "instagram", "paragraphs": ["Hook line.", "Useful body."]}],
            "video": None, "story_id": None,
        })
    return json.dumps({"theme": "Clean work", "posts": posts})


def response(text: str, tokens_in: int = 100, tokens_out: int = 400):
    usage = SimpleNamespace(prompt_token_count=tokens_in, candidates_token_count=tokens_out,
                            thoughts_token_count=0)
    return SimpleNamespace(text=text, usage_metadata=usage)


class FakeClient:
    """Plays back a script of responses or exceptions, recording each call."""

    def __init__(self, script):
        self.script = list(script)
        self.calls: list[dict] = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def api_error(code: int) -> errors.APIError:
    return errors.APIError(code, {"error": {"code": code, "message": f"HTTP {code}", "status": "X"}})


def provider(client, **kw) -> GeminiTextProvider:
    return GeminiTextProvider(api_key="", model="m1", fallback_models=("m2",), client=client,
                              sleep=lambda s: None, **kw)


# ---- prompt ---------------------------------------------------------------------

def test_prompt_is_built_from_the_brand_profile(brand):
    system, user = render_week_prompt(brand, allocate_slots(brand, 7), WEEK)
    assert brand.name in system and brand.voice.summary in system
    assert "no verified figures on file" in system           # no claim is verified yet
    assert "Verified facts you may state" in system and "12 weeks" in system
    assert "GD-X9" not in system  # the catalogue code is internal: the model never sees it
    assert "Not verified, so do not say these about the course" in system
    assert "never a price or fee" in system
    assert "Monday 23 November 2026" in user
    assert user.count('pillar "') == 7 and "success_story" not in user
    for name in brand.platforms:
        assert name in user


# ---- Gemini provider ----------------------------------------------------------

def test_success_records_usage_and_joins_paragraphs(brand):
    client = FakeClient([response(draft_json())])
    plan, usage = provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert len(plan.posts) == 2 and plan.posts[0].captions[0].text == "Hook line.\n\nUseful body."
    assert (usage.model, usage.input_tokens, usage.output_tokens, usage.attempts) == ("m1", 100, 400, 1)
    config = client.calls[0]["config"]
    assert config.response_mime_type == "application/json" and config.system_instruction


def test_transient_errors_are_retried(brand):
    client = FakeClient([api_error(503), api_error(429), response(draft_json())])
    _, usage = provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert usage.attempts == 3 and [c["model"] for c in client.calls] == ["m1"] * 3


def test_bad_json_gets_a_repair_prompt(brand):
    client = FakeClient([response("not json"), response(draft_json())])
    plan, _ = provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert len(plan.posts) == 2
    assert "rejected" in client.calls[1]["contents"]


def test_unknown_model_falls_back(brand):
    client = FakeClient([api_error(404), response(draft_json())])
    _, usage = provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert usage.model == "m2"


def test_auth_failure_stops_immediately(brand):
    client = FakeClient([api_error(403)])
    with pytest.raises(ProviderError):
        provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert len(client.calls) == 1


def test_gives_up_with_a_clear_message(brand):
    client = FakeClient([api_error(503)] * 6)
    with pytest.raises(ProviderError) as err:
        provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert "SampleTextProvider" in str(err.value) and len(client.calls) == 6


def test_missing_key_is_a_config_error():
    with pytest.raises(ConfigError):
        GeminiTextProvider(api_key="", model="m1")


def test_client_is_never_vertex(monkeypatch, brand):
    """Even with GOOGLE_GENAI_USE_VERTEXAI set, calls must go to the AI Studio key path."""
    seen = {}

    class Recorder:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self.models = FakeClient([response(draft_json())])

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "1")
    monkeypatch.setattr("google.genai.Client", Recorder)
    GeminiTextProvider(api_key="k", model="m1").plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert seen["api_key"] == "k" and seen["vertexai"] is False
    assert seen["http_options"].timeout == 300_000  # a stalled call fails instead of hanging


# ---- sample provider ---------------------------------------------------------------

def test_sample_week_loads_for_every_platform(brand):
    plan, usage = SampleTextProvider().plan_week(brand, allocate_slots(brand, 7), WEEK)
    assert len(plan.posts) == 7 and usage.provider == "sample"
    assert all({c.platform for c in p.captions} == set(brand.platforms) for p in plan.posts)


def test_missing_sample_is_a_config_error(brand, settings):
    (settings.brand_dir / "sample_week.yaml").unlink()
    with pytest.raises(ConfigError):
        SampleTextProvider().plan_week(brand, allocate_slots(brand, 7), WEEK)


# ---- demo with Gemini (faked) -------------------------------------------------------


# ---- CLI --------------------------------------------------------------------------


def daily_quota_error() -> errors.APIError:
    return errors.APIError(429, {"error": {"code": 429, "message": "You exceeded your current quota", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})


def test_spent_daily_quota_is_not_retried_and_is_explained(brand):
    client = FakeClient([daily_quota_error(), response(draft_json())])
    _, usage = provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert [c["model"] for c in client.calls] == ["m1", "m2"]  # no pointless retries on m1
    assert usage.model == "m2" and "daily request limit" in usage.fallback_reason


def test_overload_fallback_is_explained(brand):
    client = FakeClient([api_error(503)] * 3 + [response(draft_json())])
    _, usage = provider(client).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert usage.model == "m2" and "overloaded" in usage.fallback_reason


def test_preferred_model_has_no_fallback_reason(brand):
    _, usage = provider(FakeClient([response(draft_json())])).plan_week(brand, allocate_slots(brand, 2), WEEK)
    assert usage.fallback_reason == ""
