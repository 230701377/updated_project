"""Trigger words for the ``high_risk_language_density`` finding.

The density finding is a catch-all: many different words can push a clause
over the NLP score threshold. This module holds the three lexicons used by the
NLP scorer and one deterministic helper that names the trigger word(s) that
fired. The trigger name is stored in the finding explanation (evidence and
description) and the mitigation map uses it to pick a policy
(``high_risk_language_density:<trigger>`` in ``mitigation_map_v1.json``).

It changes no detection logic and no severity: the score is still computed in
``app.services.ai.risk._nlp_score`` from the same three sets.
"""
from __future__ import annotations

import re
from typing import List, Optional

HIGH_RISK_LEXICON = {
    "unlimited", "uncapped", "without limitation", "liquidated damages",
    "irrevocable", "sole discretion", "unilaterally", "immediately terminate",
    "no warranty", "as is", "assigns all", "non-compete", "worldwide",
    "punitive", "forfeiture",
}
MEDIUM_RISK_LEXICON = {
    "exclusively", "perpetual", "penalty", "penalties", "waive",
    "minimum commitment", "notwithstanding",
}
AMBIGUITY_LEXICON = {
    "might", "could", "as applicable", "as determined", "in its discretion",
    "as needed", "from time to time",
}

#: Order used to pick one primary trigger when a clause contains several.
#: Specific, actionable words come before the open-ended phrases, so
#: "including without limitation any warranty" picks "as is"/"no warranty"
#: before "without limitation" where both occur.
TRIGGER_PRIORITY = (
    "punitive",
    "liquidated damages",
    "irrevocable",
    "as is",
    "no warranty",
    "sole discretion",
    "unilaterally",
    "immediately terminate",
    "assigns all",
    "non-compete",
    "worldwide",
    "unlimited",
    "uncapped",
    "exclusively",
    "perpetual",
    "penalty",
    "penalties",
    "forfeiture",
    "without limitation",
)

TRIGGER_IN_EVIDENCE = re.compile(r"trigger:\s*([^;\n]+)", re.IGNORECASE)


def density_triggers(body: Optional[str]) -> List[str]:
    """Return every lexicon term present in ``body``, most specific first.

    Matching is the same substring test that ``_nlp_score`` uses (lower-case
    text, ``term in text``), so a term listed here is a term that contributed
    to the score.
    """
    text = (body or "").lower()
    order = list(TRIGGER_PRIORITY)
    order += sorted(t for t in HIGH_RISK_LEXICON if t not in order)
    order += sorted(t for t in MEDIUM_RISK_LEXICON if t not in order)
    order += sorted(t for t in AMBIGUITY_LEXICON if t not in order)
    return [term for term in order if term in text]


def primary_density_trigger(body: Optional[str]) -> Optional[str]:
    """The one trigger word that names this density finding, or None."""
    triggers = density_triggers(body)
    return triggers[0] if triggers else None


def trigger_from_evidence(evidence: Optional[str]) -> Optional[str]:
    """Read the stored trigger from an evidence text such as
    ``NLP density score: 2.50; trigger: irrevocable``.
    """
    match = TRIGGER_IN_EVIDENCE.search(evidence or "")
    if not match:
        return None
    value = match.group(1).strip().strip(".")
    return value.lower() or None
