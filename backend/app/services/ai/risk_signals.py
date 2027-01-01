"""Deterministic guards that stop the risk detectors from reading a clause backwards.

The regex rules and the supervised risk model both match *phrases*. A phrase
such as "liability shall not exceed the fees paid" contains the tokens that flag
unlimited liability, but it means the opposite. This module centralises the
small amount of legal reading needed to tell those apart:

* **cap** - the clause actually limits exposure (a cap, a fee-based ceiling, an
  exclusion of consequential damages). A capped clause is never "unlimited
  liability", and it satisfies the "must have a liability cap" check.
* **exception** - the clause limits or carves out something ("except",
  "other than", "provided that", "excluding"), which inverts the reading of a
  bare "no limitation" phrase.
* **mutual** - the obligation runs both ways ("each party", "either party",
  "mutual", "reciprocal"). A mutual indemnity is the standard, balanced form
  and not a one-sided risk.
* **negation** - the clause forbids the conduct the rule looks for
  ("shall not assign", "may not terminate").
* **protective** - a short clause that is standard drafting rather than a risk
  (notice provisions, counterparts, severability, entire agreement).

Everything here is deterministic and cheap; it runs on the clause text only.
"""
from __future__ import annotations

import re
from typing import Pattern

CAP_PATTERNS: tuple[Pattern, ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bshall not exceed\b",
        r"\b(?:is|are|shall be) (?:expressly )?limited to\b",
        r"\bliability (?:of|for) [^.]{0,60}\b(?:is|shall be) limited\b",
        r"\b(?:aggregate )?liability [^.]{0,80}\blimited to\b",
        r"\bcap(?:ped)? (?:at|on|of)\b",
        # "Liability shall be capped except in cases of fraud." The cap still
        # exists; the exception narrows it. Without this pattern the clause
        # reads as uncapped, which is the opposite of what it says.
        r"\b(?:is|are|shall be|will be) (?:expressly )?capped\b",
        r"\bliability [^.]{0,40}\bcapped\b",
        r"\bmaximum aggregate liability\b",
        r"\bnot (?:be )?liable for (?:any )?(?:indirect|consequential|incidental|special)\b",
        r"\bexclude[sd]? (?:any )?(?:indirect|consequential|incidental|special) damages\b",
        r"\bshall have no liability for (?:indirect|consequential)\b",
        # Common commercial cap wordings seen in real SEC exhibits.
        r"\bin no event (?:shall|will)\b[^.]{0,240}\bexceed\b",
        r"\b(?:shall|will) not be liable\b[^.]{0,240}\bexceed(?:s)?\b",
        r"\bexceed(?:s)?\s+(?:the\s+)?(?:total\s+)?amount\s+(?:actually\s+)?(?:paid|received)\b",
        r"\bwhich in the aggregate exceed(?:s)?\b",
        r"\b(?:aggregate|cumulative) liability\b[^.]{0,120}\b(?:exceed|exceeds|limited)\b",
        r"\bmaximum (?:aggregate |cumulative )?liability\b",
        r"\bliability[^.]{0,60}\bshall be limited\b",
        r"\blimited to the (?:total )?(?:fees|amount|sum)\b",
    )
)

EXCEPTION_PATTERNS: tuple[Pattern, ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bexcept (?:as|for|to the extent)\b",
        r"\bother than\b",
        r"\bprovided (?:that|however)\b",
        r"\bexcluding\b",
        r"\bnotwithstanding\b",
        r"\bsubject to\b",
        r"\bsolely to the extent\b",
    )
)

MUTUAL_PATTERNS: tuple[Pattern, ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\beach party\b",
        r"\beither party\b",
        r"\bboth parties\b",
        r"\bmutual(?:ly)?\b",
        r"\breciprocal\b",
        r"\bthe parties (?:shall|agree)\b",
    )
)

ONE_SIDED_PATTERNS: tuple[Pattern, ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bcustomer shall be indemnified\b",
        r"\bvendor shall indemnify\b",
        r"\bsupplier shall indemnify\b",
        r"\bcontractor (?:shall|agrees to) indemnify\b",
        r"\bregardless of (?:the )?(?:customer'?s?|company'?s?) (?:sole |contributory )?negligence\b",
        r"\bany and all\b",
        r"\bwhatsoever\b",
    )
)

NEGATION_PATTERNS: tuple[Pattern, ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bshall not\b",
        r"\bmay not\b",
        r"\bis not permitted\b",
        r"\bwill not\b",
        r"\bno party (?:shall|may)\b",
        r"\bneither party (?:shall|may)\b",
    )
)

AFFIRMATIVE_UNLIMITED_PATTERNS: tuple[Pattern, ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bunlimited liability\b",
        r"\buncapped liability\b",
        r"\bliability (?:shall be|is) unlimited\b",
        r"\bwithout (?:any )?limit(?:ation)? of liability\b",
        r"\bno (?:limitation of liability|liability cap)\b",
        r"\bshall not be subject to any (?:limitation|cap)\b",
    )
)

PROTECTIVE_CATEGORIES = {
    "notices",
    "counterparts",
    "severability",
    "entire_agreement",
    "waiver",
    "amendment",
    "signatures",
    "definitions",
    "boilerplate",
    "governing_law",
    "jurisdiction",
}


def _search_any(patterns: tuple[Pattern, ...], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def has_liability_cap(text: str) -> bool:
    """True when the clause limits or excludes exposure."""
    return _search_any(CAP_PATTERNS, text)


def has_exception(text: str) -> bool:
    return _search_any(EXCEPTION_PATTERNS, text)


def is_mutual(text: str) -> bool:
    return _search_any(MUTUAL_PATTERNS, text)


def is_one_sided(text: str) -> bool:
    return _search_any(ONE_SIDED_PATTERNS, text)


def is_negated(text: str) -> bool:
    return _search_any(NEGATION_PATTERNS, text)


NEGATED_UNLIMITED_PATTERNS: tuple[Pattern, ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        # "Neither party shall have unlimited liability."
        r"\b(?:not|no|neither|never|nor|none)\b[^.]{0,40}\bunlimited\b",
        r"\bunlimited\b[^.]{0,30}\b(?:shall not|may not|is not|are not|will not)\b",
        r"\bnot\s+(?:be\s+)?unlimited\b",
        r"\bno\s+(?:party|one)\b[^.]{0,30}\bunlimited\b",
    )
)


def states_unlimited_liability(text: str) -> bool:
    """True only for an affirmative statement of unlimited exposure.

    A negation is checked first and unconditionally. "Neither party shall have
    unlimited liability" contains the phrase "unlimited liability" but forbids
    it; an earlier version tested the affirmation first and returned True.
    """
    if _search_any(NEGATED_UNLIMITED_PATTERNS, text):
        return False
    if not _search_any(AFFIRMATIVE_UNLIMITED_PATTERNS, text):
        if not re.search(r"\bunlimited\b", text, re.IGNORECASE):
            return False
    return not has_liability_cap(text)


def is_protective_category(category: str | None) -> bool:
    return (category or "").strip().lower() in PROTECTIVE_CATEGORIES


def is_mutual_indemnity(text: str) -> bool:
    """A balanced indemnity: mutual wording and no one-sided amplifiers."""
    return is_mutual(text) and not is_one_sided(text)


def clause_risk_direction(text: str) -> str:
    """Coarse reading used by the detectors: ``capped``, ``mutual`` or ``open``."""
    if has_liability_cap(text):
        return "capped"
    if is_mutual(text):
        return "mutual"
    return "open"
