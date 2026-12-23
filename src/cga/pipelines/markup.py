"""Two-tone headline markup.

    Line breaks:  a newline starts a new line. Without one, the text wraps.
    Tones:        [start there.]          accent (the default tone in brackets)
                  [accent: start there.]  the same, written out
                  [ink: not later.]          near-black, for a contrast line on blue and gradient
                  [muted: in spring]         greyed out, light cards
                  [highlight: outdoors.]     the rare green, light cards only ([green: ...] also works)

A marked phrase may span a line break. Unknown tone names and stray brackets
are errors, so a typo cannot silently print in the wrong colour.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TONES = ("primary", "accent", "ink", "muted", "highlight")
_MARK = re.compile(r"\[(?:(\w+)\s*:\s*)?([^\[\]]+)\]")


@dataclass(frozen=True)
class Run:
    text: str
    tone: str


def parse_headline(markup: str) -> list[list[Run]]:
    """Split markup into lines of tone runs."""
    text = markup.strip()
    runs: list[Run] = []
    pos = 0
    for match in _MARK.finditer(text):
        if match.start() > pos:
            runs.append(Run(text[pos:match.start()], "primary"))
        tone = (match.group(1) or "accent").lower()
        if tone == "green":
            tone = "highlight"
        if tone not in TONES:
            raise ValueError(f"unknown tone {tone!r} in headline; use one of {', '.join(TONES)}")
        runs.append(Run(match.group(2), tone))
        pos = match.end()
    if pos < len(text):
        runs.append(Run(text[pos:], "primary"))
    if any("[" in r.text or "]" in r.text for r in runs):
        raise ValueError(f"unbalanced brackets in headline: {markup!r}")

    lines: list[list[Run]] = [[]]
    for run in runs:
        for i, part in enumerate(run.text.split("\n")):
            if i:
                lines.append([])
            if part:
                lines[-1].append(Run(part, run.tone))
    return [line for line in lines if "".join(r.text for r in line).strip()]


def plain_text(markup: str) -> str:
    """The headline as readers see it, on one line: for checks, captions, reports."""
    return " ".join("".join(r.text for r in line).strip() for line in parse_headline(markup))


def strip_markup(markup: str) -> str:
    """Best-effort removal of brackets from markup that does not parse."""
    return re.sub(r"\[(?:\w+\s*:\s*)?|\]", "", markup)


def has_accent(markup: str) -> bool:
    return any(run.tone != "primary" for line in parse_headline(markup) for run in line)


def accent_share(markup: str) -> float:
    """Share of the headline's words that are in a marked (second-colour) tone."""
    total = marked = 0
    for line in parse_headline(markup):
        for run in line:
            n = len(run.text.split())
            total += n
            if run.tone != "primary":
                marked += n
    return marked / total if total else 0.0


MAX_ACCENT_SHARE = 0.6  # the second colour is for the punchline, not most of the card


def accent_last_line(markup: str) -> str:
    """Mark the final line as the accent: the brand's default two-tone treatment,
    applied when a headline arrives with no marked phrase."""
    lines = [line.strip() for line in markup.strip().split("\n") if line.strip()]
    if not lines:
        return markup
    if len(lines) == 1:
        return markup  # a single unbroken line: nothing sensible to split off
    lines[-1] = f"[{lines[-1]}]"
    return "\n".join(lines)


def tidy(markup: str) -> str:
    """Trim each line and collapse spaces, keeping the line breaks."""
    lines = [" ".join(line.split()) for line in (markup or "").strip().split("\n")]
    return "\n".join(line for line in lines if line)
