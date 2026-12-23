"""Price table and console confirmations.

The table (config/prices.yaml) holds published prices. A confirmation is a
separate, dated record that a human checked one SKU against the live billing
console. Paid calls need a fresh confirmation; estimates do not.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from ..errors import ConfigError, UnknownPriceError

KINDS = ("video", "image", "tts", "text")


def _dec(value: Any, where: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001 - any bad literal is a config problem
        raise ConfigError(f"prices.yaml: {where} is not a number: {value!r}") from exc
    if number < 0:
        raise ConfigError(f"prices.yaml: {where} cannot be negative")
    return number


@dataclass(frozen=True)
class Sku:
    kind: str
    model: str
    label: str
    status: str
    premium: bool
    free_tier: bool
    source: str
    data: dict[str, Any]

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.model}"


class PriceTable:
    def __init__(self, skus: dict[str, Sku], recorded_on: date | None, path: Path | None = None):
        self._skus = skus
        self.recorded_on = recorded_on
        self.path = path

    # ---- loading ---------------------------------------------------------
    @classmethod
    def load(cls, path: Path) -> "PriceTable":
        if not path.is_file():
            raise ConfigError(f"Price table not found: {path}")
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
        return cls.from_dict(raw, path)

    @classmethod
    def from_dict(cls, raw: dict[str, Any], path: Path | None = None) -> "PriceTable":
        skus: dict[str, Sku] = {}
        for kind in KINDS:
            for model, entry in (raw.get(kind) or {}).items():
                if not isinstance(entry, dict):
                    raise ConfigError(f"prices.yaml: {kind}.{model} must be a mapping")
                sku = Sku(
                    kind=kind,
                    model=str(model),
                    label=str(entry.get("label", model)),
                    status=str(entry.get("status", "unknown")),
                    premium=bool(entry.get("premium", False)),
                    free_tier=bool(entry.get("free_tier", False)),
                    source=str(entry.get("source", "")),
                    data=entry,
                )
                skus[sku.key] = sku
        recorded = (raw.get("meta") or {}).get("recorded_on")
        if isinstance(recorded, str):
            recorded = date.fromisoformat(recorded)
        return cls(skus, recorded if isinstance(recorded, date) else None, path)

    # ---- lookup ----------------------------------------------------------
    def get(self, kind: str, model: str) -> Sku:
        sku = self._skus.get(f"{kind}:{model}")
        if sku is None:
            known = ", ".join(sorted(s.model for s in self._skus.values() if s.kind == kind))
            raise UnknownPriceError(
                f"No {kind} price on file for {model!r}. Known {kind} models: {known or 'none'}. "
                f"Add it to config/prices.yaml after checking the provider's pricing page."
            )
        return sku

    def all(self, kind: str | None = None) -> list[Sku]:
        return [s for s in self._skus.values() if kind is None or s.kind == kind]

    def video_rate(self, model: str, resolution: str, audio: bool) -> Decimal:
        sku = self.get("video", model)
        by_res = sku.data.get("per_second") or {}
        if resolution not in by_res:
            raise UnknownPriceError(
                f"{model} has no price for {resolution}. Available: {', '.join(by_res) or 'none'}."
            )
        field = "with_audio" if audio else "video_only"
        if field not in by_res[resolution]:
            raise UnknownPriceError(f"{model} {resolution} has no {field} price")
        return _dec(by_res[resolution][field], f"video.{model}.per_second.{resolution}.{field}")

    def video_durations(self, model: str) -> list[int]:
        return [int(d) for d in self.get("video", model).data.get("durations_s", [])]

    def image_rate(self, model: str, resolution: str) -> Decimal:
        sku = self.get("image", model)
        per_image = {str(k): v for k, v in (sku.data.get("per_image") or {}).items()}
        if resolution not in per_image:
            raise UnknownPriceError(
                f"{model} has no price for {resolution}. Available: {', '.join(per_image) or 'none'}."
            )
        return _dec(per_image[resolution], f"image.{model}.per_image.{resolution}")

    def tts_rate(self, model: str) -> tuple[Decimal, int]:
        sku = self.get("tts", model)
        rate = _dec(sku.data.get("per_million_chars", 0), f"tts.{model}.per_million_chars")
        return rate, int(sku.data.get("free_chars_per_month", 0))

    def text_rates(self, model: str) -> tuple[Decimal, Decimal]:
        sku = self.get("text", model)
        return (
            _dec(sku.data.get("input_per_million", 0), f"text.{model}.input_per_million"),
            _dec(sku.data.get("output_per_million", 0), f"text.{model}.output_per_million"),
        )


class PriceConfirmations:
    """Dated records that a human checked a SKU against the billing console."""

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict[str, str]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Could not read {self.path}: {exc}") from exc
        return data if isinstance(data, dict) else {}

    def confirmed_on(self, sku_key: str) -> date | None:
        value = self._read().get(sku_key)
        try:
            return date.fromisoformat(value) if value else None
        except ValueError:
            return None

    def age_days(self, sku_key: str, today: date) -> int | None:
        confirmed = self.confirmed_on(sku_key)
        return None if confirmed is None else (today - confirmed).days

    def is_fresh(self, sku_key: str, today: date, max_age_days: int) -> bool:
        age = self.age_days(sku_key, today)
        return age is not None and 0 <= age <= max_age_days

    def confirm(self, sku_key: str, today: date) -> None:
        data = self._read()
        data[sku_key] = today.isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
