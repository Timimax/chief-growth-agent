"""The video pipeline, with fake clips made by ffmpeg instead of a paid model."""

import shutil
import subprocess
from decimal import Decimal

import pytest

from cga.costs import Estimator, Ledger, PriceConfirmations, PriceTable, SpendGate, approve_up_to
from cga.errors import SpendError
from cga.video import SHOTS, build_srt, make_ad, scene_prompts
from conftest import make_settings

LITE = "veo-3.1-lite-generate-001"
SCRIPT = "Good soil is half the work so start there today"
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


def fake_clip(prompt, path):
    ffmpeg("-f", "lavfi", "-i", "color=c=teal:s=180x320:d=1:r=10", "-pix_fmt", "yuv420p", str(path))


def fake_voice(script, path):
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=300:duration=3", str(path))


@pytest.fixture
def job(project, clock):
    settings = make_settings(project, CGA_MODE="paid", CGA_BUDGET_MONTHLY_USD="5")
    ledger = Ledger(settings.ledger_file, now=clock)
    prices = PriceConfirmations(settings.price_confirmations_file)
    prices.confirm(f"video:{LITE}", ledger.today())
    gate = SpendGate(settings, prices, ledger, confirm=approve_up_to(Decimal("1")))
    return dict(gate=gate, estimator=Estimator(PriceTable.load(settings.prices_file)), model=LITE,
                make_voice=fake_voice, run_id="r1"), ledger


def test_each_scene_uses_a_different_shot():
    prompts = scene_prompts("Someone plants a seed", "Natural")
    assert len(prompts) == 4 and all(p.startswith(s) for p, s in zip(prompts, SHOTS))
    assert "Cool" in prompts[0] and "Warm" in prompts[3]


def test_captions_cover_the_whole_voiceover():
    srt = build_srt("one two three four five", duration=10)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:06,000\nONE TWO THREE")
    assert "00:00:06,000 --> 00:00:10,000\nFOUR FIVE" in srt
    assert build_srt("", 10) == ""


@needs_ffmpeg
def test_makes_both_shapes(job, tmp_path):
    kw, ledger = job
    portrait, landscape = make_ad("Planting", SCRIPT, tmp_path / "ad", make_clip=fake_clip, **kw)

    def size(path):
        return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                               "stream=width,height", "-of", "csv=p=0", str(path)],
                              capture_output=True, text=True).stdout.strip()
    assert size(portrait) == "180,320" and size(landscape) == "1920,1080"
    assert ledger.spent_this_month() == Decimal("0.96")


@needs_ffmpeg
def test_retry_does_not_pay_twice_for_finished_clips(job, tmp_path):
    kw, ledger = job
    made = []

    def breaks_on_third(prompt, path):
        made.append(prompt)
        if len(made) == 3:
            raise RuntimeError("provider failed")
        fake_clip(prompt, path)

    with pytest.raises(RuntimeError):
        make_ad("Planting", SCRIPT, tmp_path / "ad", make_clip=breaks_on_third, **kw)
    make_ad("Planting", SCRIPT, tmp_path / "ad", make_clip=breaks_on_third, **kw)
    assert len(made) == 5                                   # clips 1 and 2 were reused
    assert ledger.spent_this_month() == Decimal("1.20")     # 5 clips at $0.24


def test_no_budget_means_no_model_call(project, clock, tmp_path, job):
    kw, _ = job
    settings = make_settings(project)                       # free mode
    kw["gate"] = SpendGate(settings, PriceConfirmations(tmp_path / "p.json"),
                           Ledger(tmp_path / "l.jsonl", now=clock))
    with pytest.raises(SpendError):
        make_ad("Planting", SCRIPT, tmp_path / "ad",
                make_clip=lambda *_: pytest.fail("must not run"), **kw)
