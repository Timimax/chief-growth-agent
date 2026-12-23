"""Cost estimates. Pure arithmetic over the price table: no network, no side effects."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from ..errors import UnknownPriceError
from .prices import PriceTable

CENT = Decimal("0.01")
MILLION = Decimal(1_000_000)


def usd(amount: Decimal) -> str:
    """Format for people: $0.96, and sub-cent amounts as $0.0034."""
    if amount == 0:
        return "$0.00"
    if amount < CENT:
        return f"${amount.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)}"
    return f"${amount.quantize(CENT, rounding=ROUND_HALF_UP):,}"


@dataclass(frozen=True)
class CostLine:
    sku: str  # "video:veo-3.1-lite-generate-001"; empty for free, local work
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    total: Decimal
    premium: bool = False
    note: str = ""


@dataclass(frozen=True)
class Estimate:
    operation: str
    lines: tuple[CostLine, ...]

    @property
    def total(self) -> Decimal:
        return sum((line.total for line in self.lines), Decimal(0))

    @property
    def is_free(self) -> bool:
        return self.total == 0

    @property
    def premium(self) -> bool:
        return any(line.premium for line in self.lines)

    @property
    def paid_skus(self) -> tuple[str, ...]:
        """SKUs that actually cost money in this estimate."""
        seen: list[str] = []
        for line in self.lines:
            if line.total > 0 and line.sku and line.sku not in seen:
                seen.append(line.sku)
        return tuple(seen)

    def describe(self) -> str:
        rows = [f"{self.operation}: {usd(self.total)}"]
        for line in self.lines:
            suffix = f"  ({line.note})" if line.note else ""
            rows.append(f"  {line.description}: {usd(line.total)}{suffix}")
        return "\n".join(rows)

    def to_dict(self) -> dict:
        return {
            "operation": self.operation,
            "total_usd": str(self.total),
            "premium": self.premium,
            "lines": [
                {
                    "sku": line.sku,
                    "description": line.description,
                    "quantity": str(line.quantity),
                    "unit": line.unit,
                    "unit_price_usd": str(line.unit_price),
                    "total_usd": str(line.total),
                    "premium": line.premium,
                    "note": line.note,
                }
                for line in self.lines
            ],
        }


class Estimator:
    def __init__(self, prices: PriceTable):
        self.prices = prices

    def video(
        self, model: str, clips: int, seconds_per_clip: int, resolution: str, audio: bool
    ) -> Estimate:
        if clips <= 0 or seconds_per_clip <= 0:
            raise ValueError("clips and seconds_per_clip must be positive")
        allowed = self.prices.video_durations(model)
        if allowed and seconds_per_clip not in allowed:
            raise UnknownPriceError(
                f"{model} only generates clips of {', '.join(map(str, allowed))} seconds; "
                f"asked for {seconds_per_clip}."
            )
        sku = self.prices.get("video", model)
        rate = self.prices.video_rate(model, resolution, audio)
        seconds = Decimal(clips * seconds_per_clip)
        sound = "with audio" if audio else "video only"
        line = CostLine(
            sku=sku.key,
            description=f"{sku.label}, {clips} x {seconds_per_clip}s at {resolution}, {sound}",
            quantity=seconds,
            unit="second",
            unit_price=rate,
            total=seconds * rate,
            premium=sku.premium,
            note="preview model" if sku.status == "preview" else "",
        )
        return Estimate(operation="video", lines=(line,))

    def image(self, model: str, count: int, resolution: str) -> Estimate:
        if count <= 0:
            raise ValueError("count must be positive")
        sku = self.prices.get("image", model)
        rate = self.prices.image_rate(model, resolution)
        line = CostLine(
            sku=sku.key,
            description=f"{sku.label}, {count} image{'s' if count != 1 else ''} at {resolution}",
            quantity=Decimal(count),
            unit="image",
            unit_price=rate,
            total=Decimal(count) * rate,
            premium=sku.premium,
        )
        return Estimate(operation="image", lines=(line,))

    def tts(self, chars: int, model: str = "chirp3-hd", chars_used_this_month: int = 0) -> Estimate:
        if chars < 0 or chars_used_this_month < 0:
            raise ValueError("character counts cannot be negative")
        sku = self.prices.get("tts", model)
        rate, free_allowance = self.prices.tts_rate(model)
        free_left = max(0, free_allowance - chars_used_this_month)
        billable = max(0, chars - free_left)
        note = ""
        if billable == 0 and free_allowance:
            note = f"inside the {free_allowance:,} free characters per month"
        line = CostLine(
            sku=sku.key,
            description=f"{sku.label}, {chars:,} characters",
            quantity=Decimal(billable),
            unit="billable character",
            unit_price=rate / MILLION,
            total=Decimal(billable) * rate / MILLION,
            premium=sku.premium,
            note=note,
        )
        return Estimate(operation="voiceover", lines=(line,))

    def text(self, model: str, input_tokens: int, output_tokens: int, free_tier: bool) -> Estimate:
        """Text generation. On the free tier the total is zero; the note records
        what the same call would cost on the paid tier."""
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("token counts cannot be negative")
        sku = self.prices.get("text", model)
        rate_in, rate_out = self.prices.text_rates(model)
        paid_cost = (Decimal(input_tokens) * rate_in + Decimal(output_tokens) * rate_out) / MILLION
        on_free_tier = free_tier and sku.free_tier
        line = CostLine(
            sku=sku.key,
            description=f"{sku.label}, {input_tokens:,} tokens in / {output_tokens:,} out",
            quantity=Decimal(input_tokens + output_tokens),
            unit="token",
            unit_price=Decimal(0) if on_free_tier else paid_cost,
            total=Decimal(0) if on_free_tier else paid_cost,
            note=f"free tier; would be {usd(paid_cost)} on the paid tier" if on_free_tier else "",
        )
        return Estimate(operation="text", lines=(line,))

    @staticmethod
    def free(operation: str, description: str) -> Estimate:
        """Local work that costs nothing (Pillow posters, ffmpeg, file writes)."""
        line = CostLine(
            sku="",
            description=description,
            quantity=Decimal(1),
            unit="run",
            unit_price=Decimal(0),
            total=Decimal(0),
            note="runs locally",
        )
        return Estimate(operation=operation, lines=(line,))

    @staticmethod
    def combine(operation: str, *estimates: Estimate) -> Estimate:
        lines: list[CostLine] = []
        for estimate in estimates:
            lines.extend(estimate.lines)
        return Estimate(operation=operation, lines=tuple(lines))
