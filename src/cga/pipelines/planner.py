"""Week planning that does not need a model: which pillar goes on which day,
and tidying whatever a text provider hands back."""

from __future__ import annotations

from dataclasses import dataclass

from ..brand import Brand
from ..logging_setup import get_logger
from .attribution import dedupe_keywords
from .markup import MAX_ACCENT_SHARE, accent_last_line, accent_share, has_accent, parse_headline, strip_markup
from .models import PlatformCaption, WeekPlan

log = get_logger("planner")

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MAX_VIDEO_CONCEPTS = 2  # video is the expensive step; a week proposes at most two


@dataclass(frozen=True)
class Slot:
    day: int            # 1 is Monday
    pillar_id: str
    pillar_label: str
    brief: str

    @property
    def day_name(self) -> str:
        return DAY_NAMES[self.day - 1]


def pillar_counts(brand: Brand, n_posts: int) -> dict[str, int]:
    """Split n posts across pillars by share (largest remainder).

    Pillars that need a real student story get no slots while the brand has no
    verified story; their share is spread over the others. The alternative is a
    model inventing a testimonial, which is exactly what must not happen.
    """
    has_stories = bool(brand.publishable_stories())
    usable = [p for p in brand.content.pillars if has_stories or not p.requires_story]
    if not usable:
        raise ValueError("no usable content pillars: every pillar needs a story and none exist")
    total_share = sum(p.share for p in usable)
    exact = {p.id: n_posts * p.share / total_share for p in usable}
    counts = {pid: int(value) for pid, value in exact.items()}
    leftover = n_posts - sum(counts.values())
    for pid in sorted(exact, key=lambda k: (exact[k] - counts[k], exact[k]), reverse=True)[:leftover]:
        counts[pid] += 1
    return counts


def allocate_slots(brand: Brand, n_posts: int) -> list[Slot]:
    """Assign a pillar to each post and spread posts over the week.

    Pillars are interleaved (most frequent first) so the same kind of post does
    not run on consecutive days more than it has to.
    """
    counts = pillar_counts(brand, n_posts)
    by_id = {p.id: p for p in brand.content.pillars}
    remaining = dict(counts)
    order: list[str] = []
    previous = None
    while sum(remaining.values()):
        choices = sorted((pid for pid, c in remaining.items() if c), key=lambda k: -remaining[k])
        pick = next((pid for pid in choices if pid != previous), choices[0])
        order.append(pick)
        remaining[pick] -= 1
        previous = pick

    slots = []
    for index, pid in enumerate(order):
        day = min(7, int(index * 7 / n_posts) + 1)
        pillar = by_id[pid]
        slots.append(Slot(day=day, pillar_id=pid, pillar_label=pillar.label, brief=pillar.brief))
    return slots


def normalise_plan(plan: WeekPlan, brand: Brand, slots: list[Slot]) -> WeekPlan:
    """Make a provider's plan safe to build on.

    Trims extra posts, fills in a caption for any platform the provider skipped,
    makes keywords unique, and caps the number of video concepts.
    """
    if not plan.posts:
        raise ValueError("the plan contains no posts")
    posts = sorted(plan.posts, key=lambda p: p.day)[: len(slots)]
    if len(posts) < len(slots):
        log.warning("Plan has %d posts; %d were requested.", len(posts), len(slots))

    for post in posts:
        known = {c.platform: c for c in post.captions if c.platform in brand.platforms and c.text}
        fallback = next(iter(known.values()), None) or next((c for c in post.captions if c.text), None)
        if fallback is None:
            raise ValueError(f"post on day {post.day} has no caption text")
        post.captions = [
            known.get(name) or PlatformCaption(platform=name, text=fallback.text)
            for name in brand.platforms
        ]

    for post in posts:
        # Headlines must parse; the format uses two tones, so a
        # headline that arrives without a marked phrase gets its last line marked.
        try:
            parse_headline(post.headline)
        except ValueError as exc:
            log.warning("Day %d headline markup is invalid (%s); brackets removed.", post.day, exc)
            post.headline = strip_markup(post.headline)
        if not has_accent(post.headline):
            post.headline = accent_last_line(post.headline)
        elif accent_share(post.headline) > MAX_ACCENT_SHARE:
            # Pale second-colour text is low contrast on blue backgrounds; keep it
            # to the punchline.
            post.headline = accent_last_line(strip_markup(post.headline))

    videos = 0
    for post in posts:
        if post.video:
            videos += 1
            if videos > MAX_VIDEO_CONCEPTS:
                post.video = None

    dedupe_keywords(posts)
    return WeekPlan(theme=plan.theme, posts=posts)
