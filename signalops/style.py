"""Writing rules: a company's own style, checked by code on every draft a prospect will read or hear.

Broken rules live in a review's `issues` under a prefix of their own, so they can be checked again without
labelling the lines again.
"""

import re

from .models import Channel, Draft, WritingRules

PREFIX = "Writing rule: "
INTERNAL: tuple[Channel, ...] = ("handoff",)  # Notes for a colleague, not for a prospect.
EMAILS: tuple[Channel, ...] = ("email", "follow_up")
APOSTROPHES = str.maketrans("’‘", "''")


def _pattern(phrase: str) -> re.Pattern[str]:
    """Whole words, any case, any white space between them. A phrase that ends in a symbol may touch a word."""
    phrase = phrase.translate(APOSTROPHES)
    words = r"\s+".join(re.escape(word) for word in phrase.split())
    start = r"(?<!\w)" if re.match(r"\w", phrase) else ""
    end = r"(?!\w)" if re.search(r"\w$", phrase) else ""
    return re.compile(start + words + end, re.IGNORECASE)


def word_limit(channel: Channel, limit: int, rules: WritingRules | None) -> int:
    """The tighter of the channel's own limit and the company's."""
    return min(limit, rules.email_words) if rules and rules.email_words and channel in EMAILS else limit


def broken(channel: Channel, body: str, rules: WritingRules) -> list[str]:
    if channel in INTERNAL:
        return []
    text = body.translate(APOSTROPHES)
    found = [f"{PREFIX}take out “{phrase}”." for phrase in rules.avoid if _pattern(phrase).search(text)]
    words = len(body.split())
    if rules.email_words and channel in EMAILS and words > rules.email_words:
        found.append(f"{PREFIX}this has {words} words. Your limit is {rules.email_words}.")
    if rules.no_exclamation and "!" in body:
        found.append(f"{PREFIX}take out the exclamation marks.")
    return found


def breaks(draft: Draft) -> list[str]:
    return [issue for issue in draft.review.issues if issue.startswith(PREFIX)]


def apply(draft: Draft, rules: WritingRules | None) -> bool:
    """Check a draft that has been fact-checked. Only the style part of its review changes. Returns whether it did."""
    review = draft.review
    issues = [issue for issue in review.issues if not issue.startswith(PREFIX)]
    issues += broken(draft.channel, draft.body, rules) if rules else []
    if issues == review.issues:
        return False
    review.issues = issues
    review.status = "needs_review" if issues else "pass"
    review.score = max(0, 100 - 25 * len(issues))
    return True


def summary(rules: WritingRules) -> str:
    """For the audit log."""
    count = len(rules.avoid)
    parts = [f"{count} phrase{'' if count == 1 else 's'} to avoid"] if count else []
    parts += [f"emails up to {rules.email_words} words"] if rules.email_words else []
    parts += ["no exclamation marks"] if rules.no_exclamation else []
    return ", ".join(parts) or "No rules"
