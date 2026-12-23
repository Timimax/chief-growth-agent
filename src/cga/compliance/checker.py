"""Fact and promise check. Rule-based, so it is free, instant and repeatable.

The agent owns creative judgment: tone, angle, hook, wording, length. None of
that holds a post. A post is held for exactly two kinds of problem:

  1. Unconfirmed FACTS about a course or programme: an offer that is not
     marked confirmed, a detail of a confirmed offer that is not among its
     verified facts (price, cohort dates, a different duration, an unverified
     feature), statistics about the programme, scarcity lines, testimonials
     and success stories that are not on file.
  2. Outcome PROMISES that would need evidence: guarantees, income figures,
     "get a job in 12 weeks".

Severities:
  block   must not be published as written (unverifiable by nature, or a hard
          platform limit)
  review  held until a person confirms the fact or the evidence
  info    noted in plan.json for the curious; never holds a post
"""

from __future__ import annotations

import re

from ..brand import Brand
from ..pipelines.models import Finding, PlatformPost, PostPlan

# Used by an automatic tightening pass; length never holds a post.
CARD_MAX_WORDS = 14
CARD_MAX_LINE = 22

_FLAGS = re.IGNORECASE

# Numbers that read as proof: percentages, money, "300+", "10k".
_NUMERIC = re.compile(
    r"\d+(?:[.,]\d+)?\s?%"
    r"|(?:₦|\$|£|€|\bNGN|\bUSD)\s?\d[\d,.]*\s?(?:k|m|million|billion)?"
    r"|\b\d[\d,.]*\s?(?:k|m)\b(?!\w)"
    r"|\b\d{2,}\+",
    _FLAGS,
)
_MONEY = re.compile(r"₦|\$|£|€|\bNGN\b|\bUSD\b|\bnaira\b|\bdollars?\b", _FLAGS)
_EARNING = re.compile(r"\b(?:earn(?:s|ed|ing)?|salary|salaries|income|paid|paying|make|making)\b", _FLAGS)
# A price: a currency sign followed by anything ("₦X" counts), or price words with an amount.
_PRICE = re.compile(
    r"(?:₦|\bNGN\b|\bnaira\b|\$|£|€)\s?[\w,.]+"
    r"|\b(?:price|priced|costs?|fees?|tuition|discount|scholarship|payment plan|instal+ments?)\b"
    r"[^.!?\n]{0,25}?(?:\d|free\b)",
    _FLAGS,
)
_MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_COHORT_DATE = re.compile(
    r"\b(?:cohort|class(?:es)?|enrol+ment|registration|admissions?|applications?|intake)s?\b[^.!?\n]{0,25}?"
    r"\b(?:starts?|begins?|opens?|closes?|ends?|kicks? off|deadline)\b[^.!?\n]{0,20}?"
    r"(?:\b\d{1,2}(?:st|nd|rd|th)?\b|" + _MONTHS + r"\b|\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|\bnext week\b|\btomorrow\b)"
    r"|\b(?:starts?|begins?|kicks? off)\s+(?:on\s+)?(?:\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTHS + r"|" + _MONTHS + r"\s+\d{1,2})\b",
    _FLAGS,
)
_DURATION = re.compile(r"\b(\d{1,2}|one|two|three|four|six|eight|ten|twelve|sixteen)[- ]?(weeks?|months?)\b", _FLAGS)
_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "six": 6, "eight": 8, "ten": 10,
                 "twelve": 12, "sixteen": 16}

_GUARANTEES = (
    (re.compile(r"\bguarantee[ds]?\b", _FLAGS), "guarantee"),
    (re.compile(r"\b100\s?%", _FLAGS), "absolute promise (100%)"),
    (re.compile(r"\brisk[- ]free\b", _FLAGS), "risk-free promise"),
    (re.compile(r"\b(?:you will|you'll|we will|we'll) get (?:you )?(?:a job|hired|employed)\b", _FLAGS),
     "job outcome promise"),
    (re.compile(r"\bjobs? (?:is |are )?(?:assured|certain)\b", _FLAGS), "job outcome promise"),
)
_TIME_BOUND = re.compile(
    r"\b(?:in|within)\s+(?:just\s+|only\s+)?(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\s+"
    r"(?:days?|weeks?|months?)\b",
    _FLAGS,
)
# Words that turn a time span into a promised result.
_OUTCOME = re.compile(
    r"\b(?:jobs?|hired|hire|roles?|offers?|employ(?:ed|ment)?|careers?|salar(?:y|ies)|earn\w*|income|"
    r"clients?|placements?|promot\w+|remote work|work abroad)\b",
    _FLAGS,
)
_PROMISE_VERB = re.compile(r"\b(?:get|land|secure|win|bag)s?\b[^.!?\n]{0,30}?\b(?:jobs?|roles?|offers?|hired|clients?)\b",
                           _FLAGS)
_SCARCITY = re.compile(
    r"\b(?:spots?|seats?|slots?|places?) (?:are |is )?(?:limited|filling|running out)\b"
    r"|\blimited (?:spots?|seats?|slots?|places?)\b"
    r"|\bonly \d+ (?:spots?|seats?|slots?|places?)\b"
    r"|\blast chance\b|\bclos(?:es|ing) (?:soon|tonight|today)\b",
    _FLAGS,
)
# A sentence speaking about the brand's own programme rather than the world.
_PROGRAMME_CONTEXT = re.compile(
    r"\b(?:our|we|we're|we've|us|join|enrol\w*|students?|graduates?|alumni|learners?|cohorts?|"
    r"programmes?|programs?|courses?|classes|bootcamp)\b",
    _FLAGS,
)
_URL = re.compile(r"https?://\S+")
# A quotation followed by an attribution: “...” — Adaeze K.
_TESTIMONIAL = re.compile(r"[“\"][^”\"]{20,}[”\"]\s*[—–-]\s*[A-Z][\w.]+", re.UNICODE)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def _sentence_at(text: str, pos: int) -> str:
    start = max(text.rfind(".", 0, pos), text.rfind("!", 0, pos), text.rfind("?", 0, pos),
                text.rfind("\n", 0, pos)) + 1
    ends = [i for i in (text.find(c, pos) for c in ".!?\n") if i != -1]
    return text[start:min(ends) if ends else len(text)]


def _excerpt(text: str, start: int, end: int, pad: int = 30) -> str:
    left, right = max(0, start - pad), min(len(text), end + pad)
    snippet = text[left:right].replace("\n", " ")
    return ("…" if left else "") + snippet + ("…" if right < len(text) else "")


def _finding(severity: str, rule: str, where: str, message: str, text: str = "",
             span: tuple[int, int] | None = None) -> Finding:
    return Finding(severity=severity, rule=rule, where=where, message=message,
                   excerpt=_excerpt(text, *span) if span else "")


# ---- facts and promises in any copy ---------------------------------------------------

def check_text(brand: Brand, text: str, where: str) -> list[Finding]:
    """Check one piece of copy. `where` labels it in the report."""
    findings: list[Finding] = []
    # Links are not copy: a URL-encoded space ("%20") must not read as "20%".
    text = _URL.sub("", text or "")
    if not text.strip():
        return findings

    # Programme facts the brand has listed but not verified (72%, 300+ graduates ...).
    verified_spans: list[tuple[int, int]] = []
    for claim in brand.claims:
        for pattern in claim.patterns:
            for match in re.finditer(pattern, text, _FLAGS):
                if claim.verified:
                    verified_spans.append(match.span())
                else:
                    findings.append(_finding(
                        "block", "unverified-claim", where,
                        f"Unverified claim: {claim.statement}. Record the evidence in brand.yaml "
                        f"(claims.{claim.id}) before using it.", text, match.span()))
    flagged = [f.excerpt for f in findings]

    def covered(span: tuple[int, int]) -> bool:
        return any(s <= span[0] and span[1] <= e for s, e in verified_spans)

    # Numbers used as proof: held when they are about the programme, noted otherwise.
    price_spans = [m.span() for m in _PRICE.finditer(text)]
    for match in _NUMERIC.finditer(text):
        if covered(match.span()) or _excerpt(text, *match.span()) in flagged:
            continue
        if any(s <= match.start() < e for s, e in price_spans) and not _EARNING.search(_sentence_at(text, match.start())):
            continue  # reported below as a price
        sentence = _sentence_at(text, match.start())
        if _MONEY.search(match.group(0)) and _EARNING.search(sentence):
            findings.append(_finding("block", "income-claim", where,
                                     "Income claim: an outcome promise. Only publish earnings you can document.",
                                     text, match.span()))
        elif _PROGRAMME_CONTEXT.search(sentence):
            findings.append(_finding("review", "programme-statistic", where,
                                     "A number about the programme. Add it to brand.yaml claims with its "
                                     "source, or remove it.", text, match.span()))
        else:
            findings.append(_finding("info", "general-statistic", where,
                                     "A general statistic. Not held; make sure it is accurate.", text, match.span()))

    # Prices are programme facts the catalogue has not verified.
    for match in _PRICE.finditer(text):
        if _EARNING.search(_sentence_at(text, match.start())):
            continue  # an earnings figure, handled above
        findings.append(_finding("review", "price", where,
                                 "States a price or fee, which is not among the verified course facts.",
                                 text, match.span()))

    for match in _COHORT_DATE.finditer(text):
        findings.append(_finding("review", "cohort-dates", where,
                                 "States cohort or enrolment dates, which are not among the verified course facts.",
                                 text, match.span()))

    for pattern, label in _GUARANTEES:
        for match in pattern.finditer(text):
            if covered(match.span()):
                continue
            findings.append(_finding("block", "guarantee", where,
                                     f"Reads as a {label}. Outcomes cannot be promised.", text, match.span()))

    # A time span is only a promise when it is tied to a result ("a job in 12 weeks").
    for match in _TIME_BOUND.finditer(text):
        if covered(match.span()) or _excerpt(text, *match.span()) in flagged:
            continue
        if _OUTCOME.search(_sentence_at(text, match.start())):
            findings.append(_finding("review", "outcome-promise", where,
                                     "Ties a result (job, role, income) to a time span: an outcome promise "
                                     "that needs evidence.", text, match.span()))

    for match in _SCARCITY.finditer(text):
        findings.append(_finding("review", "scarcity", where,
                                 "Scarcity line: a claim about the cohort that is not verified.", text, match.span()))

    for match in _TESTIMONIAL.finditer(text):
        findings.append(_finding("block", "testimonial", where,
                                 "Looks like a quoted testimonial. Only stories listed in brand.yaml with "
                                 "permission may be quoted.", text, match.span()))

    # Voice is the agent's call; off-voice phrases are noted, never held.
    for phrase in brand.voice.banned_phrases:
        for match in re.finditer(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text, _FLAGS):
            findings.append(_finding("info", "brand-voice", where,
                                     f"Off-voice phrase: \"{phrase}\". Not held.", text, match.span()))
    return findings


# ---- facts about specific offers ----------------------------------------------------------

def _first_match(patterns: list[str], texts: dict[str, str]) -> tuple[str, str, re.Match] | None:
    for where, text in texts.items():
        for pattern in patterns:
            match = re.search(pattern, text, _FLAGS)
            if match:
                return where, text, match
    return None


def _duration_weeks(match: re.Match) -> float:
    raw = match.group(1).lower()
    n = int(raw) if raw.isdigit() else _WORD_NUMBERS.get(raw, 0)
    return n * (4.0 if match.group(2).lower().startswith("month") else 1.0)


def check_offers(brand: Brand, texts: dict[str, str]) -> list[Finding]:
    """Facts about the brand's courses. An unconfirmed offer holds any post that
    describes it. A confirmed offer lets its verified facts through and holds
    anything beyond them."""
    findings: list[Finding] = []
    texts = {where: _URL.sub("", text or "") for where, text in texts.items()}

    for offer in brand.offers:
        mention = _first_match(offer.patterns(), texts)

        # The catalogue code is an internal reference: it must never appear in copy.
        if offer.code:
            for where, text in texts.items():
                for match in re.finditer(r"(?<![\w-])" + re.escape(offer.code) + r"(?![\w-])", text, _FLAGS):
                    findings.append(_finding(
                        "block", "internal-code", where,
                        f"Contains the internal catalogue code {offer.code}. Delete it from the copy, then post.",
                        text, match.span()))
        if not offer.confirmed:
            if mention:
                where, text, match = mention
                findings.append(_finding(
                    "review", "unconfirmed-offer", where,
                    f"Describes {offer.name}, whose details are not confirmed. Check them, then set "
                    f"confirmed: true and list the verified facts in brand.yaml.", text, match.span()))
            continue

        # Features of a confirmed offer that the catalogue does not verify. They count
        # when the post names the offer, or the sentence speaks about our programme.
        for claim in offer.unverified_claims:
            for where, text in texts.items():
                for match in re.finditer(claim.pattern, text, _FLAGS):
                    if mention or _PROGRAMME_CONTEXT.search(_sentence_at(text, match.start())):
                        findings.append(_finding(
                            "review", "unverified-offer-detail", where,
                            f"States \"{claim.label}\" about {offer.name}; that is not among its verified "
                            f"facts ({offer.verified_by or 'brand.yaml'}). Verify it, or remove it.",
                            text, match.span()))
                        break

        # A duration other than the verified one, in a post about this offer.
        if mention and offer.duration_weeks:
            for where, text in texts.items():
                for match in _DURATION.finditer(text):
                    if abs(_duration_weeks(match) - offer.duration_weeks) > 0.01:
                        findings.append(_finding(
                            "review", "unverified-offer-detail", where,
                            f"States a duration for {offer.name} other than the verified "
                            f"{offer.duration_weeks} weeks.", text, match.span()))

        # A job or client promise in a post about a course is an outcome promise.
        if mention:
            for where, text in texts.items():
                for match in _PROMISE_VERB.finditer(text):
                    if _TIME_BOUND.search(_sentence_at(text, match.start())):
                        continue  # already reported as an outcome promise
                    findings.append(_finding(
                        "review", "outcome-promise", where,
                        f"Promises a result from {offer.name}: an outcome that needs evidence.",
                        text, match.span()))
    return findings


# ---- a whole post ----------------------------------------------------------------------

def check_post(brand: Brand, plan: PostPlan, platform_posts: list[PlatformPost]) -> list[Finding]:
    """All findings for one post across its card copy, captions and voiceover."""
    findings: list[Finding] = []

    pillar = next((p for p in brand.content.pillars if p.id == plan.pillar), None)
    if pillar is None:
        findings.append(Finding(
            severity="block", rule="unknown-pillar", where="plan",
            message=f"Pillar \"{plan.pillar}\" is not defined in brand.yaml.",
        ))
    elif pillar.requires_story:
        allowed = {s.id for s in brand.publishable_stories()}
        if not plan.story_id or plan.story_id not in allowed:
            findings.append(Finding(
                severity="block", rule="story-required", where="plan",
                message=(f"\"{pillar.label}\" posts need a real student story with permission. "
                         f"Add one under stories in brand.yaml."),
            ))
    if plan.story_id and plan.story_id not in {s.id for s in brand.publishable_stories()}:
        if not any(f.rule == "story-required" for f in findings):
            findings.append(Finding(
                severity="block", rule="story-required", where="plan",
                message=f"Story \"{plan.story_id}\" is not a verified story with permission.",
            ))

    texts = {"headline": plan.headline_text, "subtext": plan.subtext, "eyebrow": plan.eyebrow}
    texts.update({f"caption:{p.platform}": p.caption for p in platform_posts})
    if plan.video:
        texts["voiceover"] = plan.video.voiceover_script

    findings.extend(check_offers(brand, texts))
    for where, text in texts.items():
        findings.extend(check_text(brand, text, where))

    for item in platform_posts:
        limit = brand.platforms[item.platform].caption_limit
        if len(item.caption) > limit:  # a hard platform limit, not a style judgment
            findings.append(Finding(
                severity="block", rule="caption-length", where=f"caption:{item.platform}",
                message=f"Caption is {len(item.caption):,} characters; {item.platform} accepts {limit:,}.",
            ))

    # The same line trips the same rule on every caption that repeats it; report
    # each distinct problem once per place.
    unique: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()
    for finding in findings:
        key = (finding.rule, finding.where, finding.excerpt)
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique
