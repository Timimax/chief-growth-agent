"""Text providers: where a week's copy comes from.

  GeminiTextProvider  the Gemini API through an AI Studio key. Never Vertex: the
                      client is built with vertexai=False regardless of what the
                      environment says, because the free tier only exists on the
                      AI Studio path.
  SampleTextProvider  a hand-written week stored in the brand folder. Needs no
                      key and no network, so the demo and the tests always run.

Prompts are not written in this file. They are rendered from templates in
cga/prompts with the brand profile and the week's slots passed in at runtime.
"""

from __future__ import annotations

import time
from datetime import date
from importlib import resources
from typing import Any, Callable, Protocol

import yaml
from jinja2 import Environment, StrictUndefined
from pydantic import BaseModel, ValidationError

from ..brand import Brand
from ..errors import ConfigError, ProviderError
from ..logging_setup import get_logger, redact
from ..pipelines.models import PlatformCaption, PostPlan, Usage, VideoConcept, WeekDraft, WeekPlan
from ..pipelines.planner import Slot

log = get_logger("text")

RETRYABLE = {408, 429, 500, 502, 503, 504}
MODEL_UNAVAILABLE = {400, 404}
SPLIT_MARKER = "---USER---"


# A stalled connection must fail, not hang the run. The SDK also sends this to
# Google as the server-side deadline (X-Server-Timeout), so it must cover a full
# week plan from the main model: about 60-120 s normally, longer under load.
# At 120 s the server cut busy-day requests off with HTTP 504.
REQUEST_TIMEOUT_S = 300


def daily_quota_hit(exc: Exception) -> bool:
    """True when a 429 is the free tier's per-day request cap, not a short burst
    limit or an overload. Retrying within minutes cannot help; it resets daily
    (midnight Pacific time, about 09:00 in Lagos)."""
    if getattr(exc, "code", None) != 429:
        return False
    return "PerDay" in str(getattr(exc, "details", "") or "")


def make_gemini_client(api_key: str, timeout_s: float = REQUEST_TIMEOUT_S):
    """The only way this app builds a Gemini client: AI Studio key, never Vertex
    (even if GOOGLE_GENAI_USE_VERTEXAI is set), with a request timeout."""
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        vertexai=False,
        http_options=types.HttpOptions(timeout=int(timeout_s * 1000)),  # milliseconds
    )


class TightenedHeadlines(BaseModel):
    headlines: list[str]


class TextProvider(Protocol):
    name: str

    def plan_week(self, brand: Brand, slots: list[Slot], week_start: date) -> tuple[WeekPlan, Usage]:
        ...


# ---- prompt rendering ----------------------------------------------------------

def render_week_prompt(brand: Brand, slots: list[Slot], week_start: date) -> tuple[str, str]:
    """Return (system_instruction, user_prompt) rendered from the template."""
    template_text = (
        resources.files("cga.prompts").joinpath("week_plan.md.j2").read_text(encoding="utf-8")
    )
    env = Environment(undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    rendered = env.from_string(template_text).render(
        brand=brand,
        slots=slots,
        week_start=week_start,
        platforms=list(brand.platforms),
        verified_claims=[c for c in brand.claims if c.verified],
        stories=brand.publishable_stories(),
        confirmed_offers=[o for o in brand.offers if o.confirmed],
        unconfirmed_offers=[o for o in brand.offers if not o.confirmed],
    )
    if SPLIT_MARKER not in rendered:
        raise ConfigError("week_plan.md.j2 must contain the ---USER--- marker")
    system, user = rendered.split(SPLIT_MARKER, 1)
    return system.strip(), user.strip()


# ---- Gemini ----------------------------------------------------------------------

class GeminiTextProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str,
        fallback_models: tuple[str, ...] = (),
        *,
        client: Any | None = None,
        max_attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        temperature: float = 0.8,
    ):
        if not api_key and client is None:
            raise ConfigError(
                "GOOGLE_API_KEY is not set. Create a key at https://aistudio.google.com/apikey "
                "in a project without billing enabled, and put it in .env."
            )
        self.models = tuple(dict.fromkeys([model, *fallback_models]))
        self.max_attempts = max_attempts
        self.temperature = temperature
        self._sleep = sleep
        self._client = client
        self._api_key = api_key

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = make_gemini_client(self._api_key)
        return self._client

    def _generate(self, system: str, user: str, schema: type, parse: Callable[[str], Any],
                  what: str) -> tuple[Any, Usage]:
        """One structured Gemini call with retries, a repair prompt for malformed
        replies, and fallback through the configured models."""
        from google.genai import errors, types

        client = self._get_client()
        total_in = total_out = attempts = 0
        last_problem = "no attempt made"
        problems: list[str] = []

        for model in self.models:
            repair = ""
            for attempt in range(1, self.max_attempts + 1):
                attempts += 1
                try:
                    response = client.models.generate_content(
                        model=model,
                        contents=user + repair,
                        config=types.GenerateContentConfig(
                            system_instruction=system,
                            response_mime_type="application/json",
                            response_schema=schema,
                            temperature=self.temperature,
                        ),
                    )
                except errors.APIError as exc:
                    code = getattr(exc, "code", None)
                    if daily_quota_hit(exc):
                        last_problem = (f"{model} has used its free-tier daily request limit; it resets "
                                        f"at midnight Pacific time (about 09:00 in Lagos)")
                        log.warning("Gemini call failed (%s)", last_problem)
                        problems.append(last_problem)
                        break  # retrying today cannot help; give the next model a chance
                    last_problem = redact(f"{model}: HTTP {code} {getattr(exc, 'message', exc)}")
                    log.warning("Gemini call failed (%s)", last_problem)
                    if code in RETRYABLE and attempt < self.max_attempts:
                        self._sleep(min(30.0, 2.0 ** attempt))
                        continue
                    if code in RETRYABLE or code in MODEL_UNAVAILABLE:
                        problems.append(f"{model} was unavailable (HTTP {code}, "
                                        f"{'overloaded' if code in (500, 502, 503, 504) else 'rate limited' if code == 429 else 'not found'})")
                        break  # give the next model a chance
                    raise ProviderError(f"Gemini rejected the request ({last_problem}).") from exc
                except Exception as exc:  # network failure, DNS, timeout
                    last_problem = redact(f"{model}: {type(exc).__name__}: {exc}")
                    log.warning("Gemini call failed (%s)", last_problem)
                    if attempt < self.max_attempts:
                        self._sleep(min(30.0, 2.0 ** attempt))
                        continue
                    break

                usage = getattr(response, "usage_metadata", None)
                total_in += int(getattr(usage, "prompt_token_count", 0) or 0)
                total_out += int(getattr(usage, "candidates_token_count", 0) or 0)
                total_out += int(getattr(usage, "thoughts_token_count", 0) or 0)

                try:
                    result = parse(getattr(response, "text", None) or "")
                except (ValidationError, ValueError) as exc:
                    last_problem = f"{model}: reply did not match the expected shape ({exc})"[:400]
                    log.warning("Gemini reply rejected (%s)", last_problem)
                    repair = (
                        "\n\nYour previous reply was rejected: it must be valid JSON matching the "
                        "schema, with every required field filled in. Reply again in full."
                    )
                    continue

                return result, Usage(
                    provider=self.name, model=model, input_tokens=total_in,
                    output_tokens=total_out, attempts=attempts,
                    fallback_reason="; ".join(dict.fromkeys(problems)) if model != self.models[0] else "",
                )

        raise ProviderError(
            f"Gemini did not return a usable {what} after {attempts} attempt(s). "
            f"Last problem: {last_problem}. Check the key and model IDs, or use the offline "
            f"SampleTextProvider."
        )

    def plan_week(self, brand: Brand, slots: list[Slot], week_start: date) -> tuple[WeekPlan, Usage]:
        system, user = render_week_prompt(brand, slots, week_start)

        def parse(text: str) -> WeekPlan:
            plan = WeekDraft.model_validate_json(text).to_plan()
            if not plan.posts:
                raise ValueError("no posts returned")
            return plan

        return self._generate(system, user, WeekDraft, parse, "week plan")

    def tighten_headlines(self, brand: Brand, headlines: list[str], max_words: int = 12) -> tuple[list[str], Usage]:
        """A focused second pass: cut over-long card headlines down to size.
        Models follow a single, narrow instruction far better than a word budget
        buried in a long brief."""
        system, _ = render_week_prompt(brand, [], date.today())
        listing = "\n".join(f"{i}. {h!r}" for i, h in enumerate(headlines, start=1))
        user = (
            f"These card headlines are too long. Rewrite each one to at most {max_words} words, "
            "keeping its idea and its point of view.\n\n"
            "Format, exactly as before: 3 to 5 short lines separated by \\n, each line at most 18 "
            "characters; the punchline in square brackets, e.g. "
            "'Good soil\\nis half the work.\\n[Start there.]'. "
            "One idea, not two sentences. Same truth rules as always.\n\n"
            f"Return exactly {len(headlines)} headlines, in the same order.\n\n{listing}"
        )

        def parse(text: str) -> list[str]:
            result = TightenedHeadlines.model_validate_json(text).headlines
            if len(result) != len(headlines):
                raise ValueError(f"expected {len(headlines)} headlines, got {len(result)}")
            return result

        return self._generate(system, user, TightenedHeadlines, parse, "headline rewrite")


# ---- offline sample ---------------------------------------------------------------

class SampleTextProvider:
    """Loads brands/<slug>/sample_week.yaml. The copy there is written by a
    person, reviewed against the brand rules, and clearly labelled as a sample."""

    name = "sample"

    def plan_week(self, brand: Brand, slots: list[Slot], week_start: date) -> tuple[WeekPlan, Usage]:
        path = brand.folder / "sample_week.yaml"
        if not path.is_file():
            raise ConfigError(
                f"No sample week at {path}. Add one, or set GOOGLE_API_KEY and use GeminiTextProvider."
            )
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("posts"), list):
            raise ConfigError(f"{path} must contain `theme` and a list of `posts`")

        posts: list[PostPlan] = []
        for index, item in enumerate(raw["posts"], start=1):
            try:
                captions = item.get("captions") or {}
                default = captions.get("default", "")
                video = item.get("video")
                posts.append(
                    PostPlan(
                        day=item["day"],
                        pillar=item["pillar"],
                        topic=item["topic"],
                        keyword=item["keyword"],
                        headline=item["headline"],
                        subtext=item.get("subtext", ""),
                        eyebrow=item.get("eyebrow", ""),
                        captions=[
                            PlatformCaption(platform=name, text=captions.get(name) or default)
                            for name in brand.platforms
                        ],
                        hashtags=item.get("hashtags", []),
                        video=VideoConcept(**video) if video else None,
                        story_id=item.get("story_id"),
                    )
                )
            except (KeyError, TypeError, ValidationError) as exc:
                raise ConfigError(f"{path}: post {index} is invalid: {exc}") from exc

        plan = WeekPlan(theme=str(raw.get("theme", "")), posts=posts)
        return plan, Usage(provider=self.name)
