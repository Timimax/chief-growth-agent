from decimal import Decimal

import pytest

from cga.brand import load_brand
from cga.config import find_project_root, load_settings
from cga.errors import BrandError, ConfigError
from cga.logging_setup import redact


def test_defaults_are_free_and_cheapest(project):
    s = load_settings(root=project, env={})
    assert s.mode == "free" and not s.paid_enabled
    assert s.gemini_tier == "free"
    assert s.video_model == "veo-3.1-lite-generate-001"
    assert s.video_resolution == "720p" and s.video_audio is False
    # Paid work stays off until someone sets a monthly budget.
    assert s.budget_monthly_usd == Decimal("0")
    assert s.google_api_key is None


def test_env_overrides_and_paths(project):
    s = load_settings(
        root=project,
        env={"CGA_MODE": "paid", "CGA_BUDGET_MONTHLY_USD": "25", "GOOGLE_API_KEY": " abc "},
    )
    assert s.paid_enabled and s.budget_monthly_usd == Decimal("25")
    assert s.google_api_key == "abc"
    assert s.ledger_file == project / "data" / "ledger.jsonl"
    assert s.brand_dir == project / "brands" / "example-academy"


@pytest.mark.parametrize(
    "env",
    [
        {"CGA_MODE": "turbo"},
        {"CGA_BUDGET_DAILY_USD": "lots"},
        {"CGA_BUDGET_DAILY_USD": "-1"},
        {"CGA_VIDEO_CLIPS": "0"},
        {"CGA_VIDEO_AUDIO": "maybe"},
        {"CGA_VIDEO_RESOLUTION": "8k"},
        {"CGA_TEXT_MODEL": "  "},
    ],
)
def test_bad_values_are_rejected_with_the_variable_name(project, env):
    with pytest.raises(ConfigError) as err:
        load_settings(root=project, env=env)
    assert next(iter(env)) in str(err.value)


def test_vertex_flag_is_detected(project):
    assert load_settings(root=project, env={"GOOGLE_GENAI_USE_VERTEXAI": "1"}).vertex_flag_set
    assert not load_settings(root=project, env={}).vertex_flag_set


def test_find_project_root_walks_up(project, monkeypatch):
    monkeypatch.delenv("CGA_HOME", raising=False)
    nested = project / "brands" / "example-academy"
    assert find_project_root(nested) == project.resolve()


def test_find_project_root_fails_clearly(tmp_path, monkeypatch):
    monkeypatch.delenv("CGA_HOME", raising=False)
    with pytest.raises(ConfigError):
        find_project_root(tmp_path)


def test_brand_reports_setup_gaps(settings):
    brand = load_brand(settings.brands_dir, settings.brand)
    gaps = brand.setup_gaps()
    assert not any("whatsapp_number" in g for g in gaps)  # number is set
    assert not any("offers not yet confirmed" in g for g in gaps)  # Garden Design is confirmed
    assert any("stories" in g for g in gaps)
    brand.attribution.whatsapp_number = ""
    assert any("whatsapp_number" in g for g in brand.setup_gaps())


def test_missing_brand_lists_available(settings):
    with pytest.raises(BrandError) as err:
        load_brand(settings.brands_dir, "nope")
    assert "example-academy" in str(err.value)


def test_verified_claim_needs_evidence(project, settings):
    profile = settings.brand_dir / "brand.yaml"
    text = profile.read_text(encoding="utf-8").replace("verified: false", "verified: true", 1)
    profile.write_text(text, encoding="utf-8")
    with pytest.raises(BrandError) as err:
        load_brand(settings.brands_dir, settings.brand)
    assert "evidence" in str(err.value)


def test_redact_scrubs_key_shapes():
    text = "failed: key=AIzaSyA1234567890abcdefghijklmnop and Bearer abcdefghijklmnop123"
    cleaned = redact(text)
    assert "AIza" not in cleaned and "abcdefghijklmnop123" not in cleaned


