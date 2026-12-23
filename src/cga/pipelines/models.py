"""Data shapes that flow through the content pipelines.

`WeekPlan` is what a text provider returns (from Gemini or from a sample file).
`Post` is the same content after attribution, compliance and rendering.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .markup import plain_text, strip_markup, tidy

Severity = Literal["block", "review", "info"]
PostStatus = Literal["ready", "review", "blocked"]


def _squash(value: str) -> str:
    """Trim and collapse runs of spaces, keeping deliberate line breaks."""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in (value or "").strip().splitlines()]
    return "\n".join(lines).strip()


class VideoConcept(BaseModel):
    concept: str = Field(description="Story and emotional arc for a short video ad.")
    voiceover_script: str = Field(description="Exact words to be spoken.")

    @field_validator("concept", "voiceover_script")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _squash(value)


class PlatformCaption(BaseModel):
    platform: str = Field(description="Platform name, lower case, e.g. instagram.")
    text: str = Field(description="Caption body only: no links, no hashtags, no call to action.")

    @field_validator("platform")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("text")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _squash(value)


class PostPlan(BaseModel):
    day: int = Field(ge=1, le=7, description="1 is Monday, 7 is Sunday.")
    pillar: str = Field(description="Content pillar id from the brief.")
    topic: str = Field(description="Three to six words naming the subject, lower case.")
    keyword: str = Field(description="One short word people comment to get a reply.")
    headline: str = Field(
        description="Card headline as 3 to 6 short lines separated by \n, with the punchline "
                    "in square brackets for the second colour, e.g. "
                    "'Good soil\nis half the work.\n[Start there.]'"
    )
    eyebrow: str = Field(default="", description="Optional 1 to 3 word label above the headline; usually empty.")
    subtext: str = Field(default="", description="Optional supporting line under the headline; usually empty.")
    captions: list[PlatformCaption]
    hashtags: list[str] = Field(default_factory=list)
    video: VideoConcept | None = None
    story_id: str | None = Field(
        default=None, description="Id of a verified student story, when the post uses one."
    )

    @field_validator("pillar", "topic")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join((value or "").split())

    @field_validator("keyword")
    @classmethod
    def _keyword(cls, value: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9]", "", value or "").upper()
        if not 3 <= len(cleaned) <= 14:
            raise ValueError("keyword must be 3 to 14 letters or digits")
        return cleaned

    @field_validator("headline")
    @classmethod
    def _headline(cls, value: str) -> str:
        return tidy(value)

    @field_validator("eyebrow", "subtext")
    @classmethod
    def _clean(cls, value: str) -> str:
        return " ".join((value or "").split())

    @property
    def headline_text(self) -> str:
        """The headline as one plain line, without markup."""
        try:
            return plain_text(self.headline)
        except ValueError:
            return " ".join(strip_markup(self.headline).split())

    @field_validator("hashtags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for tag in value:
            cleaned = "#" + re.sub(r"[^A-Za-z0-9_]", "", tag or "")
            if len(cleaned) > 1 and cleaned.lower() not in {t.lower() for t in out}:
                out.append(cleaned)
        return out

    def caption_for(self, platform: str) -> str | None:
        for caption in self.captions:
            if caption.platform == platform:
                return caption.text
        return None


class WeekPlan(BaseModel):
    theme: str = Field(description="One line naming the week's angle.")
    posts: list[PostPlan]


# ---- the shape a model is asked to return ---------------------------------------
# Captions come back as a list of paragraphs and code joins them with blank
# lines. Asked for a single string, models tend to return one dense block, which
# reads badly on a phone.

class CaptionDraft(BaseModel):
    platform: str = Field(description="Platform name, lower case, e.g. instagram.")
    paragraphs: list[str] = Field(
        description="The caption body as 2 to 6 short paragraphs of 1 to 3 sentences each. "
                    "The first paragraph is the hook. No links, hashtags or call to action."
    )

    def to_caption(self) -> PlatformCaption:
        text = "\n\n".join(_squash(p) for p in self.paragraphs if p and p.strip())
        return PlatformCaption(platform=self.platform, text=text)


class PostDraft(PostPlan):
    captions: list[CaptionDraft]  # type: ignore[assignment]

    def to_plan(self) -> PostPlan:
        data = self.model_dump(exclude={"captions"})
        return PostPlan(**data, captions=[c.to_caption() for c in self.captions])


class WeekDraft(BaseModel):
    theme: str = Field(description="One line naming the week's angle.")
    posts: list[PostDraft]

    def to_plan(self) -> WeekPlan:
        return WeekPlan(theme=self.theme, posts=[p.to_plan() for p in self.posts])


class Usage(BaseModel):
    """What a text provider consumed. Zero for the offline sample."""

    provider: str
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    attempts: int = 1
    # Set when a fallback model wrote the copy: why the preferred model did not.
    fallback_reason: str = ""


class Finding(BaseModel):
    severity: Severity
    rule: str
    message: str
    where: str = ""    # "headline", "caption:instagram", "voiceover" ...
    excerpt: str = ""


class PlatformPost(BaseModel):
    platform: str
    ref_code: str
    caption: str            # final text: body + call to action + hashtags
    whatsapp_link: str | None
    poster_format: str = "card"
    poster_file: str = ""   # path relative to the run folder


class Post(BaseModel):
    id: str                 # p01, p02 ...
    date: date
    plan: PostPlan
    pillar_label: str
    background: str
    platforms: list[PlatformPost]
    findings: list[Finding] = Field(default_factory=list)

    @property
    def status(self) -> PostStatus:
        severities = {f.severity for f in self.findings}
        if "block" in severities:
            return "blocked"
        if "review" in severities:
            return "review"
        return "ready"

    def platform(self, name: str) -> PlatformPost | None:
        return next((p for p in self.platforms if p.platform == name), None)
