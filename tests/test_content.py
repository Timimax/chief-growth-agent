"""Content pipeline: attribution, claims check, planning, posters, run cards."""

from __future__ import annotations

from datetime import date
from urllib.parse import unquote

import pytest

from cga.brand import Claim, Story, load_brand
from cga.compliance.checker import check_post, check_text
from cga.pipelines import attribution as attr
from cga.pipelines.models import (
    CaptionDraft,
    PlatformCaption,
    PlatformPost,
    PostDraft,
    PostPlan,
    VideoConcept,
    WeekPlan,
)
from cga.pipelines.planner import MAX_VIDEO_CONCEPTS, allocate_slots, normalise_plan, pillar_counts


@pytest.fixture
def brand(settings):
    return load_brand(settings.brands_dir, settings.brand)


def plan(**overrides) -> PostPlan:
    data = dict(
        day=1, pillar="educational", topic="portfolio case studies", keyword="portfolio",
        headline="Your portfolio\nshows screens.\n[Show decisions.]", subtext="",
        captions=[PlatformCaption(platform="instagram", text="Clear thinking gets you hired.")],
        hashtags=["#UX", "ProductDesign", "#ux"],
    )
    data.update(overrides)
    return PostPlan(**data)


def rules(findings) -> set[str]:
    return {f.rule for f in findings}


# ---- attribution -------------------------------------------------------------------

def test_reference_codes_are_unique_and_readable():
    monday = date(2026, 11, 23)
    assert attr.week_code(monday) == "2648"
    assert attr.ref_code("EXA", monday, 3, "i") == "EXA264803I"
    codes = {attr.ref_code("EXA", monday, n, p) for n in range(1, 8) for p in "IFTL"}
    assert len(codes) == 28
    assert attr.bio_ref_code("EXA", "I") == "EXABIOI"


def test_next_monday():
    assert attr.next_monday(date(2026, 11, 17)) == date(2026, 11, 23)  # Tuesday
    assert attr.next_monday(date(2026, 11, 23)) == date(2026, 11, 23)  # already Monday


def test_whatsapp_link_carries_the_code(brand):
    message = attr.prefill_message(brand, "portfolio case studies", "EXA264801F")
    link = attr.whatsapp_link(brand.attribution.whatsapp_number, message)
    assert link.startswith("https://wa.me/15550100123?text=")
    decoded = unquote(link.split("text=", 1)[1])
    assert decoded == "Hi, I saw your post about portfolio case studies — code EXA264801F"
    assert " " not in link  # fully encoded
    assert attr.whatsapp_link("", message) is None


def test_whatsapp_number_is_normalised(brand):
    data = brand.attribution.model_dump()
    data["whatsapp_number"] = "+1 555 010 0123"
    assert type(brand.attribution).model_validate(data).whatsapp_number == "15550100123"
    data["whatsapp_number"] = "call me"
    with pytest.raises(ValueError):
        type(brand.attribution).model_validate(data)


def test_keywords_are_made_unique():
    plans = [plan(keyword="START"), plan(keyword="START"), plan(keyword="CHAT")]
    attr.dedupe_keywords(plans)
    assert [p.keyword for p in plans] == ["START", "START2", "CHAT"]


def test_hashtags_are_cleaned_capped_and_topped_up(brand):
    p = plan()
    assert p.hashtags == ["#UX", "#ProductDesign"]  # cleaned and de-duplicated
    tags = attr.select_hashtags(p, brand, 3)
    assert tags[:2] == ["#UX", "#ProductDesign"] and len(tags) == 3


def test_caption_cta_matches_what_the_platform_allows(brand):
    p = plan()
    link = "https://wa.me/15550100123?text=x"
    instagram = attr.build_caption(brand, brand.platforms["instagram"], "Body.", p, link)
    facebook = attr.build_caption(brand, brand.platforms["facebook"], "Body.", p, link)
    assert "wa.me" not in instagram and "PORTFOLIO" in instagram  # links are not tappable there
    assert link in facebook and "PORTFOLIO" in facebook
    assert facebook.startswith("Body.") and facebook.rstrip().endswith(tuple(brand.content.core_hashtags) + ("#ProductDesign", "#UX"))


def test_bio_links_cover_every_platform(brand):
    rows = attr.bio_links(brand)
    assert {r["platform"] for r in rows} == set(brand.platforms)
    assert all("EXABIO" in unquote(r["whatsapp_link"]) for r in rows)


# ---- claims and voice check ------------------------------------------------------------

@pytest.mark.parametrize(
    "text, rule, severity",
    [
        ("72% of our graduates get hired.", "unverified-claim", "block"),
        ("Join 300+ graduates who switched careers.", "unverified-claim", "block"),
        ("Our alumni earn $2,000 a month.", "income-claim", "block"),
        ("Guaranteed job placement after the course.", "guarantee", "block"),
        ("You'll get hired as soon as you finish.", "guarantee", "block"),
        ("Over 40% of teams now hire remotely.", "general-statistic", "info"),
        ("Over 90% of our students finish the course.", "programme-statistic", "review"),
        ("Land a remote role in 12 weeks.", "outcome-promise", "review"),
        ("Garden Design costs $150.", "price", "review"),
        ("The next cohort starts on 5 January.", "cohort-dates", "review"),
        ("Spots are limited for this cohort.", "scarcity", "review"),
        ('"This course changed everything for me, truly" — Jordan K.', "testimonial", "block"),
        ("Embark on a transformative learning journey.", "brand-voice", "info"),
    ],
)
def test_check_text_flags(brand, text, rule, severity):
    findings = check_text(brand, text, "caption:instagram")
    match = [f for f in findings if f.rule == rule]
    assert match, f"expected {rule} in {rules(findings)}"
    assert match[0].severity == severity


def test_clean_copy_passes(brand):
    text = ("Pretty screens don't get you hired. Clear thinking does. "
            "Show the problem, the options you dropped, and what changed.")
    assert check_text(brand, text, "caption") == []


def test_links_are_not_read_as_claims(brand):
    text = "Chat: https://wa.me/15550100123?text=Hi%2C%20I%20saw%20your%20post%2020%25"
    assert check_text(brand, text, "caption") == []


def test_verified_claim_is_allowed(brand):
    brand.claims = [Claim(id="rate", statement="72% hired", patterns=[r"72\s?%"],
                          verified=True, evidence="2025 cohort survey")]
    assert check_text(brand, "72% of the 2025 cohort were hired.", "caption") == []


def test_success_story_needs_a_real_story(brand):
    p = plan(pillar="success_story")
    assert "story-required" in rules(check_post(brand, p, []))
    brand.stories = [Story(id="ada", name="Ada", summary="Designer", permission=True)]
    assert "story-required" not in rules(check_post(brand, plan(pillar="success_story", story_id="ada"), []))
    assert "story-required" in rules(check_post(brand, plan(story_id="someone-else"), []))


def _held(brand, headline: str, caption: str = "") -> set[str]:
    """Rules that hold a post with this headline (and optional caption)."""
    p = plan(headline=headline, captions=[PlatformCaption(platform="instagram", text=caption or "Body.")])
    item = PlatformPost(platform="instagram", ref_code="X", caption=caption or "Body.", whatsapp_link=None)
    return {f.rule for f in check_post(brand, p, [item]) if f.severity in ("block", "review")}


def test_confirmed_course_facts_flow(brand):
    """A post describing the course on its verified facts."""
    assert _held(brand, "Garden Design.\n12 weeks.\n[Learn to design products\npeople actually use.]") == set()
    assert _held(brand, "Ready?", "Our Garden Design course runs for 12 weeks.") == set()


def test_catalogue_code_never_goes_out(brand):
    assert _held(brand, "Ready?", "Our Garden Design course (GD-X9) runs for 12 weeks.") == {"internal-code"}
    assert _held(brand, "Twelve weeks\nunder code GD-X9.\n[Built for work.]") == {"internal-code"}


def test_claims_beyond_the_verified_facts_are_held(brand):
    """Each kind of detail the catalogue does not verify."""
    assert _held(brand, "Get a garden job\n[in 12 weeks for $X]") == {"outcome-promise", "price"}
    assert "unverified-offer-detail" in _held(brand, "Hi", "Our Garden Design course runs for 8 weeks.")
    assert "unverified-offer-detail" in _held(brand, "Hi", "Our Garden Design course has daily one-on-one coaching.")
    assert "unverified-offer-detail" in _held(brand, "Hi", "Our Garden Design course is now open.")
    assert "cohort-dates" in _held(brand, "Hi", "Our next Garden Design cohort starts on 5 January.")
    assert "outcome-promise" in _held(brand, "Hi", "Join our Garden Design course and land a remote role.")


def test_verified_features_flow(brand):
    assert _held(brand, "Hi", "Our Garden Design course has weekly live sessions with senior gardeners, "
                              "projects built on real garden plans, and direct feedback on your work.") == set()


def test_generic_advice_mentioning_designers_flows(brand):
    assert _held(brand, "Ask senior gardeners\n[for feedback.]") == set()
    assert _held(brand, "Land your first\n[garden design role.]") == set()


def test_unconfirmed_offer_holds_any_post_describing_it(brand):
    from cga.brand import Offer

    brand.offers.append(Offer(name="Beekeeping", summary="A bee course."))
    assert "unconfirmed-offer" in _held(brand, "Hi", "Our Beekeeping course covers hives.")
    brand.offers[-1] = Offer(name="Beekeeping", summary="x", confirmed=True,
                             verified_by="catalogue", verified_facts=["Name: Beekeeping"])
    assert _held(brand, "Hi", "Our Beekeeping course covers hives.") == set()


def test_confirmed_offer_needs_a_source():
    from cga.brand import Offer

    with pytest.raises(ValueError):
        Offer(name="X", summary="x", confirmed=True)


def test_caption_over_the_platform_limit_is_blocked(brand):
    long = "word " * 600
    item = PlatformPost(platform="instagram", ref_code="X", caption=long, whatsapp_link=None,
                        )
    assert "caption-length" in rules(check_post(brand, plan(), [item]))


def test_voiceover_is_checked(brand):
    p = plan(video=VideoConcept(concept="A story.", voiceover_script="Guaranteed results."))
    assert any(f.where == "voiceover" for f in check_post(brand, p, []))


# ---- planning -------------------------------------------------------------------------

def test_pillars_skip_success_stories_until_one_exists(brand):
    counts = pillar_counts(brand, 7)
    assert sum(counts.values()) == 7 and "success_story" not in counts
    assert counts["educational"] >= counts["enrollment"] >= counts["behind_scenes"]

    brand.stories = [Story(id="ada", name="Ada", summary="Designer", permission=True)]
    assert pillar_counts(brand, 10)["success_story"] == 3


@pytest.mark.parametrize("n", [1, 3, 7, 14])
def test_slots_cover_the_week(brand, n):
    slots = allocate_slots(brand, n)
    assert len(slots) == n
    assert all(1 <= s.day <= 7 for s in slots)
    assert [s.day for s in slots] == sorted(s.day for s in slots)


def test_normalise_fills_trims_and_caps(brand):
    slots = allocate_slots(brand, 3)
    video = VideoConcept(concept="c", voiceover_script="v")
    raw = WeekPlan(theme="t", posts=[
        plan(day=d, keyword="SAME", video=video,
             captions=[PlatformCaption(platform="instagram", text="Body"),
                       PlatformCaption(platform="myspace", text="ignored")])
        for d in (3, 1, 2, 4)
    ])
    out = normalise_plan(raw, brand, slots)
    assert [p.day for p in out.posts] == [1, 2, 3]                 # sorted and trimmed
    assert all({c.platform for c in p.captions} == set(brand.platforms) for p in out.posts)
    assert sum(p.video is not None for p in out.posts) == MAX_VIDEO_CONCEPTS
    assert len({p.keyword for p in out.posts}) == 3


def test_draft_captions_become_paragraphs():
    draft = PostDraft(**plan().model_dump(exclude={"captions"}),
                      captions=[CaptionDraft(platform="instagram", paragraphs=["Hook.", " ", "Body  text."])])
    assert draft.to_plan().captions[0].text == "Hook.\n\nBody text."


# ---- run cards -------------------------------------------------------------------------


# ---- the whole demo -------------------------------------------------------------------


# ---- headline markup in the plan ---------------------------------------------------------

def test_headline_without_marks_gets_the_last_line_marked(brand):
    slots = allocate_slots(brand, 1)
    raw = WeekPlan(theme="t", posts=[plan(headline="Line one\nline two\nthe punchline.")])
    out = normalise_plan(raw, brand, slots)
    assert out.posts[0].headline == "Line one\nline two\n[the punchline.]"
    assert out.posts[0].headline_text == "Line one line two the punchline."


def test_broken_markup_is_stripped_not_fatal(brand):
    slots = allocate_slots(brand, 1)
    raw = WeekPlan(theme="t", posts=[plan(headline="Broken [purple: tone]\nhere")])
    out = normalise_plan(raw, brand, slots)
    assert "purple" not in out.posts[0].headline and "[" in out.posts[0].headline  # re-marked cleanly


def test_claims_check_reads_the_words_not_the_markup(brand):
    p = plan(headline="Real work.\n[ink: Real jobs.]\n12 weeks.\n[DM us.]")
    p2 = plan(headline="Land a remote job\n[in 12 weeks.]")
    assert "outcome-promise" in {f.rule for f in check_post(brand, p2, [])}


def test_style_and_length_never_hold_a_post(brand):
    """Tone, wording and length are the agent's call."""
    wordy = "A great case study\nis not a design gallery.\nIt is the story of\nhow you solved\n[a business problem.]"
    assert _held(brand, wordy) == set()
    assert _held(brand, "Embark on a\n[transformative journey.]") == set()
