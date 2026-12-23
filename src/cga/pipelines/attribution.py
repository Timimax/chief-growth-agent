"""Attribution: tie every lead back to the post that produced it.

Two capture paths, both free:

  WhatsApp link   https://wa.me/<number>?text=<prefilled message with a ref code>
                  The lead arrives with the code already typed, e.g. (Ref: EXA4703F).
  Comment keyword "Comment PORTFOLIO" under the post. One keyword per post, so
                  the keyword plus the platform it was typed on identifies the post.

Whoever logs the lead copies the code or keyword into the leads sheet. Joined
with the spend ledger and post metrics, that gives cost per lead per post.
"""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from ..brand import Brand, Platform
from .models import PostPlan


def next_monday(today: date) -> date:
    """The Monday that starts the next full week (today, if today is Monday)."""
    return today + timedelta(days=(7 - today.weekday()) % 7)


def week_code(week_start: date) -> str:
    """Two-digit ISO year plus two-digit ISO week: 2026-11-23 -> '2648'."""
    iso = week_start.isocalendar()
    return f"{iso.year % 100:02d}{iso.week:02d}"


def ref_code(prefix: str, week_start: date, sequence: int, platform_code: str) -> str:
    """EXA + 2648 + 03 + I  ->  EXA264803I (brand, week, post number, platform)."""
    return f"{prefix}{week_code(week_start)}{sequence:02d}{platform_code.upper()}"


def bio_ref_code(prefix: str, platform_code: str) -> str:
    """Standing code for the link in a profile bio: EXABIOI."""
    return f"{prefix}BIO{platform_code.upper()}"


def whatsapp_link(number: str, message: str) -> str | None:
    """Click-to-chat link, or None when the brand has no number configured."""
    if not number:
        return None
    return f"https://wa.me/{number}?text={quote(message, safe='')}"


def prefill_message(brand: Brand, topic: str, ref: str) -> str:
    return brand.attribution.prefill.format(brand=brand.name, topic=topic, ref=ref)


def dedupe_keywords(plans: list[PostPlan]) -> None:
    """Keywords must be unique within a week or comments cannot be attributed.
    Later duplicates get a number: PORTFOLIO, PORTFOLIO2."""
    seen: dict[str, int] = {}
    for plan in plans:
        count = seen.get(plan.keyword, 0) + 1
        seen[plan.keyword] = count
        if count > 1:
            plan.keyword = f"{plan.keyword[:13]}{count}"


def select_hashtags(plan: PostPlan, brand: Brand, limit: int) -> list[str]:
    """Post-specific tags first, then the brand's core tags, without repeats."""
    chosen: list[str] = []
    for tag in [*plan.hashtags, *brand.content.core_hashtags]:
        if tag.lower() not in {t.lower() for t in chosen}:
            chosen.append(tag)
        if len(chosen) >= limit:
            break
    return chosen


def call_to_action(brand: Brand, platform: Platform, keyword: str, link: str | None) -> str:
    """The tracked line appended to every caption. Written by code, not by the
    model, so attribution never depends on the model remembering to add it."""
    comment = brand.attribution.cta_comment.format(keyword=keyword)
    if platform.links_clickable and link:
        return brand.attribution.cta_link.format(link=link) + f"\nOr comment \"{keyword}\" below."
    return comment


def build_caption(
    brand: Brand, platform: Platform, body: str, plan: PostPlan, link: str | None
) -> str:
    parts = [body.strip(), call_to_action(brand, platform, plan.keyword, link)]
    tags = select_hashtags(plan, brand, platform.hashtag_limit)
    if tags:
        parts.append(" ".join(tags))
    return "\n\n".join(part for part in parts if part)


def bio_links(brand: Brand) -> list[dict[str, str]]:
    """One standing link per platform for the profile bio."""
    rows = []
    for name, platform in brand.platforms.items():
        ref = bio_ref_code(brand.attribution.ref_prefix, platform.code)
        message = prefill_message(brand, "your programmes", ref)
        rows.append(
            {
                "platform": name,
                "ref_code": ref,
                "whatsapp_link": whatsapp_link(brand.attribution.whatsapp_number, message) or "",
            }
        )
    return rows


REGISTRY_COLUMNS = (
    "ref_code", "keyword", "post_id", "date", "platform", "source", "pillar", "topic", "whatsapp_link",
)


def write_registry(path: Path, rows: list[dict[str, str]]) -> None:
    """The lookup table the leads sheet joins against (one row per post per platform)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REGISTRY_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
