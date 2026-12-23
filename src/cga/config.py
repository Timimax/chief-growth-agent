"""Settings: everything that varies between machines or deployments.

All values come from environment variables (optionally via a .env file in the
project root). Nothing here is specific to one brand; brand content lives in
brands/<slug>/brand.yaml and is loaded by cga.brand.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping

from .errors import ConfigError

MODES = ("free", "paid")
TIERS = ("free", "paid")
RESOLUTIONS = ("720p", "1080p", "4k")

# Defaults are the cheapest realistic options. Anything pricier is an explicit
# change in .env, and premium SKUs additionally need a per-run opt-in.
DEFAULTS: dict[str, str] = {
    "CGA_BRAND": "example-academy",
    "CGA_MODE": "free",
    "CGA_TIMEZONE": "Africa/Lagos",
    "CGA_LOG_LEVEL": "INFO",
    "CGA_GEMINI_TIER": "free",
    "CGA_TEXT_MODEL": "gemini-3.8-flash",
    "CGA_TEXT_FALLBACK_MODELS": "gemini-3.5-flash-lite,gemini-3.1-flash-lite",
    "CGA_IMAGE_MODEL": "gemini-3.1-flash-image",
    "CGA_IMAGE_RESOLUTION": "1K",
    "CGA_VIDEO_MODEL": "veo-3.1-lite-generate-001",
    "CGA_VIDEO_RESOLUTION": "720p",
    "CGA_VIDEO_AUDIO": "false",
    "CGA_VIDEO_CLIPS": "4",
    "CGA_VIDEO_CLIP_SECONDS": "8",
    # Caps. A cap of 0 means "no paid spend allowed at this level".
    "CGA_BUDGET_PER_RUN_USD": "3.50",
    "CGA_BUDGET_DAILY_USD": "10.00",
    "CGA_BUDGET_MONTHLY_USD": "0",
    "CGA_MAX_PRICE_AGE_DAYS": "30",
}


@dataclass(frozen=True)
class Settings:
    root: Path
    brand: str
    mode: str
    timezone: str
    log_level: str

    google_api_key: str | None
    gemini_tier: str
    text_model: str
    text_fallback_models: tuple[str, ...]

    image_model: str
    image_resolution: str
    video_model: str
    video_resolution: str
    video_audio: bool
    video_clips: int
    video_clip_seconds: int

    budget_per_run_usd: Decimal
    budget_daily_usd: Decimal
    budget_monthly_usd: Decimal
    max_price_age_days: int

    buffer_api_key: str | None
    buffer_org_id: str | None

    vertex_flag_set: bool  # GOOGLE_GENAI_USE_VERTEXAI is switched on in the environment

    # ---- paths -----------------------------------------------------------
    @property
    def brands_dir(self) -> Path:
        return self.root / "brands"

    @property
    def brand_dir(self) -> Path:
        return self.brands_dir / self.brand

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def prices_file(self) -> Path:
        return self.root / "config" / "prices.yaml"

    @property
    def ledger_file(self) -> Path:
        return self.data_dir / "ledger.jsonl"

    @property
    def price_confirmations_file(self) -> Path:
        return self.data_dir / "price_confirmations.json"

    @property
    def paid_enabled(self) -> bool:
        return self.mode == "paid"


def find_project_root(start: Path | None = None) -> Path:
    """Walk up from `start` (default: cwd) to the folder holding pyproject.toml.

    CGA_HOME overrides the search. Keeping every generated file under this root
    (never the system temp folder) is deliberate: short 8.3 temp paths on
    Windows broke ffmpeg in the previous build.
    """
    override = os.environ.get("CGA_HOME")
    if override:
        root = Path(override).expanduser().resolve()
        if not root.is_dir():
            raise ConfigError(f"CGA_HOME points at a folder that does not exist: {root}")
        return root
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "brands").is_dir():
            return candidate
    raise ConfigError(
        "Could not find the project root (a folder with pyproject.toml and brands/). "
        "Run cga from inside the project, or set CGA_HOME."
    )


def _read_env(root: Path) -> dict[str, str]:
    """Process environment wins over .env, so a shell export can override the file."""
    from dotenv import dotenv_values

    values: dict[str, str] = {}
    env_file = root / ".env"
    if env_file.is_file():
        values.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    values.update(os.environ)
    return values


def _money(env: Mapping[str, str], key: str) -> Decimal:
    raw = env.get(key, DEFAULTS[key]).strip()
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ConfigError(f"{key} must be a number of US dollars, got {raw!r}") from exc
    if not value.is_finite() or value < 0:
        raise ConfigError(f"{key} must be zero or a positive amount, got {raw!r}")
    return value


def _positive_int(env: Mapping[str, str], key: str) -> int:
    raw = env.get(key, DEFAULTS[key]).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a whole number, got {raw!r}") from exc
    if value <= 0:
        raise ConfigError(f"{key} must be greater than zero, got {raw!r}")
    return value


def _flag(env: Mapping[str, str], key: str) -> bool:
    raw = env.get(key, DEFAULTS[key]).strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off", ""):
        return False
    raise ConfigError(f"{key} must be true or false, got {raw!r}")


def _choice(env: Mapping[str, str], key: str, allowed: tuple[str, ...]) -> str:
    raw = env.get(key, DEFAULTS[key]).strip().lower()
    if raw not in allowed:
        raise ConfigError(f"{key} must be one of {', '.join(allowed)}; got {raw!r}")
    return raw


def _optional(env: Mapping[str, str], key: str) -> str | None:
    value = (env.get(key) or "").strip()
    return value or None


def load_settings(root: Path | None = None, env: Mapping[str, str] | None = None) -> Settings:
    """Build Settings. Pass `env` in tests to avoid touching the real environment."""
    root = (root or find_project_root()).resolve()
    env = dict(env) if env is not None else _read_env(root)

    def text(key: str) -> str:
        value = env.get(key, DEFAULTS[key]).strip()
        if not value:
            raise ConfigError(f"{key} is set but empty")
        return value

    vertex_raw = (env.get("GOOGLE_GENAI_USE_VERTEXAI") or "").strip().lower()
    fallbacks = env.get("CGA_TEXT_FALLBACK_MODELS", DEFAULTS["CGA_TEXT_FALLBACK_MODELS"])

    return Settings(
        root=root,
        brand=text("CGA_BRAND"),
        mode=_choice(env, "CGA_MODE", MODES),
        timezone=text("CGA_TIMEZONE"),
        log_level=text("CGA_LOG_LEVEL").upper(),
        google_api_key=_optional(env, "GOOGLE_API_KEY"),
        gemini_tier=_choice(env, "CGA_GEMINI_TIER", TIERS),
        text_model=text("CGA_TEXT_MODEL"),
        text_fallback_models=tuple(m.strip() for m in fallbacks.split(",") if m.strip()),
        image_model=text("CGA_IMAGE_MODEL"),
        image_resolution=text("CGA_IMAGE_RESOLUTION"),
        video_model=text("CGA_VIDEO_MODEL"),
        video_resolution=_choice(env, "CGA_VIDEO_RESOLUTION", RESOLUTIONS),
        video_audio=_flag(env, "CGA_VIDEO_AUDIO"),
        video_clips=_positive_int(env, "CGA_VIDEO_CLIPS"),
        video_clip_seconds=_positive_int(env, "CGA_VIDEO_CLIP_SECONDS"),
        budget_per_run_usd=_money(env, "CGA_BUDGET_PER_RUN_USD"),
        budget_daily_usd=_money(env, "CGA_BUDGET_DAILY_USD"),
        budget_monthly_usd=_money(env, "CGA_BUDGET_MONTHLY_USD"),
        max_price_age_days=_positive_int(env, "CGA_MAX_PRICE_AGE_DAYS"),
        buffer_api_key=_optional(env, "BUFFER_API_KEY"),
        buffer_org_id=_optional(env, "BUFFER_ORG_ID"),
        vertex_flag_set=vertex_raw in ("1", "true", "yes", "on"),
    )
