"""Brand profile: everything that is specific to one client.

A brand is a folder under brands/ holding brand.yaml. No pipeline contains a
brand name or phrase; they read this
profile instead. Onboarding a new client means adding a folder, not editing code.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .errors import BrandError




class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Voice(_Strict):
    summary: str
    traits: list[str] = Field(default_factory=list)
    do: list[str] = Field(default_factory=list)
    dont: list[str] = Field(default_factory=list)
    banned_phrases: list[str] = Field(default_factory=list)


class UnverifiedClaim(_Strict):
    """Something people say about a course that its verifying source does not
    confirm. Posts asserting it about the course are held for review."""

    label: str
    pattern: str  # case-insensitive regular expression

    @field_validator("pattern")
    @classmethod
    def _compile(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"bad pattern {value!r}: {exc}") from exc
        return value


class Offer(_Strict):
    """A course or programme. Unconfirmed: any post describing it is held.
    Confirmed: posts may state its verified facts freely; anything beyond them
    (price, cohort dates, a different duration, unverified features, outcome
    promises) is still held."""

    name: str
    summary: str
    confirmed: bool = False
    code: str = ""                       # catalogue code, e.g. GD-X9: internal only, never in copy
    duration_weeks: int | None = None    # verified duration; any other duration is held
    verified_by: str = ""                # the source that confirms the facts
    verified_facts: list[str] = Field(default_factory=list)  # what copy may state
    unverified_claims: list[UnverifiedClaim] = Field(default_factory=list)
    # Case-insensitive patterns that mean "this copy is talking about the offer".
    # Default: the offer's name.
    mentions: list[str] = Field(default_factory=list)

    @field_validator("mentions")
    @classmethod
    def _compile(cls, value: list[str]) -> list[str]:
        for pattern in value:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"bad pattern {pattern!r}: {exc}") from exc
        return value

    @model_validator(mode="after")
    def _source(self) -> "Offer":
        if self.confirmed and not (self.verified_by.strip() and self.verified_facts):
            raise ValueError(f"offer {self.name!r} is confirmed but has no verified_by source or verified_facts")
        return self

    def patterns(self) -> list[str]:
        return self.mentions or [re.escape(self.name)]


class Pillar(_Strict):
    id: str
    label: str
    share: float = Field(gt=0, le=1)
    brief: str = ""
    requires_story: bool = False  # only publishable with a verified story


class Content(_Strict):
    posts_per_week: int = Field(default=7, ge=1, le=28)
    pillars: list[Pillar]
    core_hashtags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shares(self) -> "Content":
        total = sum(p.share for p in self.pillars)
        if abs(total - 1.0) > 0.01:
            raise ValueError(f"pillar shares must add up to 1.0, got {total:.2f}")
        ids = [p.id for p in self.pillars]
        if len(ids) != len(set(ids)):
            raise ValueError("pillar ids must be unique")
        return self


class Platform(_Strict):
    code: str = Field(min_length=1, max_length=2)  # suffix on the reference code
    links_clickable: bool = True  # can a URL in the caption be tapped?
    caption_limit: int = 2200
    hashtag_limit: int = 5


class Attribution(_Strict):
    whatsapp_number: str = ""  # digits only, international format, no plus sign
    ref_prefix: str = Field(min_length=2, max_length=5)
    prefill: str
    cta_link: str
    cta_comment: str
    form_url: str = ""  # optional secondary capture

    @field_validator("whatsapp_number")
    @classmethod
    def _digits(cls, value: str) -> str:
        cleaned = re.sub(r"[\s+\-()]", "", value or "")
        if cleaned and not cleaned.isdigit():
            raise ValueError("use digits only, e.g. 15550100123")
        if cleaned and not 8 <= len(cleaned) <= 15:
            raise ValueError("expected 8 to 15 digits including the country code")
        return cleaned

    @field_validator("ref_prefix")
    @classmethod
    def _prefix(cls, value: str) -> str:
        if not value.isalnum():
            raise ValueError("letters and digits only")
        return value.upper()


class Claim(_Strict):
    """A factual claim the brand might make. Unverified claims block publishing."""

    id: str
    statement: str
    patterns: list[str]  # case-insensitive regular expressions
    verified: bool = False
    evidence: str = ""

    @field_validator("patterns")
    @classmethod
    def _compile(cls, value: list[str]) -> list[str]:
        for pattern in value:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"bad pattern {pattern!r}: {exc}") from exc
        return value

    @model_validator(mode="after")
    def _evidence(self) -> "Claim":
        if self.verified and not self.evidence.strip():
            raise ValueError(f"claim {self.id!r} is marked verified but has no evidence")
        return self


class Story(_Strict):
    """A real student story with permission to publish. Never invented."""

    id: str
    name: str
    summary: str
    quote: str = ""
    permission: bool = False


class Brand(_Strict):
    name: str
    short_name: str
    handle: str = ""  # social handle without the @
    tagline: str = ""
    description: str
    audience: str
    offers: list[Offer] = Field(default_factory=list)
    voice: Voice
    content: Content
    platforms: dict[str, Platform]
    attribution: Attribution
    claims: list[Claim] = Field(default_factory=list)
    stories: list[Story] = Field(default_factory=list)

    # Set by load_brand, not by the YAML file.
    slug: str = ""
    folder: Path = Path(".")

    @model_validator(mode="after")
    def _platform_codes(self) -> "Brand":
        codes = [p.code.upper() for p in self.platforms.values()]
        if len(codes) != len(set(codes)):
            raise ValueError("platform codes must be unique")
        if not self.platforms:
            raise ValueError("at least one platform is required")
        return self


    def publishable_stories(self) -> list[Story]:
        return [s for s in self.stories if s.permission]

    def setup_gaps(self) -> list[str]:
        """Things the owner still needs to fill in before real publishing."""
        gaps: list[str] = []
        if not self.attribution.whatsapp_number:
            gaps.append(
                "attribution.whatsapp_number is empty, so WhatsApp links cannot be built yet"
            )
        unconfirmed = [o.name for o in self.offers if not o.confirmed]
        if unconfirmed:
            gaps.append("offers not yet confirmed by the owner: " + ", ".join(unconfirmed))
        if not self.offers:
            gaps.append("no offers listed")
        if any(p.requires_story for p in self.content.pillars) and not self.publishable_stories():
            gaps.append("no verified student stories, so success-story posts stay blocked")
        return gaps


def _format_errors(exc: ValidationError) -> str:
    lines = []
    for err in exc.errors():
        where = ".".join(str(part) for part in err["loc"]) or "(top level)"
        lines.append(f"  {where}: {err['msg']}")
    return "\n".join(lines)


def load_brand(brands_dir: Path, slug: str) -> Brand:
    """Load and validate brands/<slug>/brand.yaml, with readable errors."""
    folder = brands_dir / slug
    profile = folder / "brand.yaml"
    if not profile.is_file():
        available = sorted(p.name for p in brands_dir.glob("*") if (p / "brand.yaml").is_file())
        hint = f" Available brands: {', '.join(available)}." if available else ""
        raise BrandError(f"No brand profile at {profile}.{hint}")
    try:
        raw = yaml.safe_load(profile.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise BrandError(f"{profile} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise BrandError(f"{profile} must contain a mapping at the top level")
    try:
        brand = Brand.model_validate(raw)
    except ValidationError as exc:
        raise BrandError(f"{profile} has problems:\n{_format_errors(exc)}") from exc

    brand.slug = slug
    brand.folder = folder

    return brand
