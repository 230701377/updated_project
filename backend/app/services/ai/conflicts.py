"""Cross-clause conflict detection.

Single-clause risk detection cannot see that two clauses contradict each other:
one caps liability while another makes it unlimited, one allows termination for
convenience while another forbids it, one promises indemnity while another
disclaims it, one says Net 30 and another Net 60, one renews automatically while
another says it does not. Those conflicts are what reviewers actually litigate
over, and they are invisible to any per-clause classifier.

This module compares clause pairs within one contract and returns findings with
the same shape as the single-clause detectors, so they can be stored and shown
in exactly the same places.
"""
from __future__ import annotations

import re
from itertools import combinations
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.ai.risk import RiskHit
from app.services.ai.risk_signals import has_liability_cap, states_unlimited_liability

_WORD_NUMBERS = {
    "ten": 10,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fortyfive": 45,
    "sixty": 60,
    "ninety": 90,
}

_DAYS_RE = re.compile(
    r"(\d{1,3}|ten|fifteen|twenty|thirty|forty[- ]?five|sixty|ninety)\s*(?:\(\d{1,3}\)\s*)?days?",
    re.IGNORECASE,
)
_NET_RE = re.compile(r"\bnet\s*(\d{1,3})\b", re.IGNORECASE)


def _body(clause) -> str:
    return (clause.get("body") if isinstance(clause, dict) else getattr(clause, "body", "")) or ""


def _heading(clause) -> str:
    if isinstance(clause, dict):
        return clause.get("heading") or clause.get("clause_number") or "Clause"
    return getattr(clause, "heading", None) or getattr(clause, "clause_number", None) or "Clause"


def _page(clause) -> Optional[int]:
    return clause.get("page_number") if isinstance(clause, dict) else getattr(clause, "page_number", None)


def _category(clause) -> str:
    value = clause.get("category") if isinstance(clause, dict) else getattr(clause, "category", None)
    return (value or "").strip().lower()


def _as_int(token: str) -> Optional[int]:
    token = token.strip().lower().replace(" ", "")
    if token.isdigit():
        return int(token)
    return _WORD_NUMBERS.get(token)


def _day_counts(text: str) -> set[int]:
    values = set()
    for match in _DAYS_RE.finditer(text or ""):
        value = _as_int(match.group(1))
        if value is not None:
            values.add(value)
    return values


def _net_days(text: str) -> set[int]:
    return {int(m.group(1)) for m in _NET_RE.finditer(text or "")}


def _finding(
    finding_type: str,
    severity: str,
    title: str,
    description: str,
    recommendation: str,
    first,
    second,
    confidence: float = 0.9,
) -> RiskHit:
    excerpt_parts = []
    for clause in (first, second):
        body = _body(clause).strip()
        if body:
            excerpt_parts.append(f"§{_heading(clause)} (p. {_page(clause)}): {body[:280]}")
    return RiskHit(
        finding_type=finding_type,
        severity=severity,
        score_rule=3.5 if severity in {"high", "critical"} else 2.0,
        score_nlp=0.0,
        score_llm=0.0,
        title=title,
        description=description,
        evidence=" | ".join(excerpt_parts),
        recommendation=recommendation,
        source_excerpt="\n\n".join(excerpt_parts) or None,
        source_page=_page(second) or _page(first),
        confidence=confidence,
    )


def detect_conflicts(clauses: Sequence) -> List[RiskHit]:
    """Compare clauses pairwise and return contradiction findings."""
    clauses = [c for c in clauses if _body(c).strip()]
    if len(clauses) < 2:
        return []

    findings: List[RiskHit] = []

    # --- liability: a cap in one clause and unlimited exposure in another -----
    unlimited = [c for c in clauses if states_unlimited_liability(_body(c))]
    capped = [c for c in clauses if has_liability_cap(_body(c))]
    if unlimited and capped:
        findings.append(
            _finding(
                "conflict:liability_cap_vs_unlimited",
                "high",
                "Liability cap contradicted by uncapped clause",
                (
                    f"'{_heading(capped[0])}' limits liability, but '{_heading(unlimited[0])}' "
                    "imposes liability without a limit. Read together, the cap may not apply."
                ),
                "Decide which clause governs, state the cap in a single place and make the "
                "other clause expressly subject to it.",
                capped[0],
                unlimited[0],
            )
        )

    # --- termination: convenience right vs express prohibition ----------------
    allows = [
        c for c in clauses
        if re.search(r"(?:may|can)\s+terminate[^.]{0,80}(?:for convenience|at any time|without cause)", _body(c), re.IGNORECASE)
    ]
    forbids = [
        c for c in clauses
        if re.search(
            r"(?:shall not|may not|no right to|is not entitled to)[^.]{0,80}terminate[^.]{0,40}(?:for convenience|without cause)",
            _body(c),
            re.IGNORECASE,
        )
    ]
    if allows and forbids:
        findings.append(
            _finding(
                "conflict:termination_convenience",
                "high",
                "Termination right contradicted",
                (
                    f"'{_heading(allows[0])}' permits termination for convenience while "
                    f"'{_heading(forbids[0])}' says no such right exists."
                ),
                "Keep one termination rule: either a convenience right with notice, or none, "
                "and remove the contradicting language.",
                allows[0],
                forbids[0],
            )
        )

    # --- termination: two different notice periods ---------------------------
    termination_clauses = [
        c for c in clauses
        if _category(c) in {"termination", "renewal", "auto_renewal"}
        or re.search(r"terminat", _body(c), re.IGNORECASE)
    ]
    if len(termination_clauses) >= 2:
        for first, second in combinations(termination_clauses, 2):
            first_days = _day_counts(_body(first))
            second_days = _day_counts(_body(second))
            if not first_days or not second_days:
                continue
            if first_days.isdisjoint(second_days):
                findings.append(
                    _finding(
                        "conflict:termination_notice",
                        "medium",
                        "Inconsistent termination notice periods",
                        (
                            f"'{_heading(first)}' refers to {sorted(first_days)} days while "
                            f"'{_heading(second)}' refers to {sorted(second_days)} days. "
                            "Parties cannot tell which notice period applies."
                        ),
                        "Align the notice periods, or state expressly which clause governs "
                        "termination and which governs renewal.",
                        first,
                        second,
                    )
                )
                break

    # --- indemnification: promise vs disclaimer -----------------------------
    promises = [
        c for c in clauses
        if re.search(r"\b(?:shall|will)\s+indemnif(?:y|ies)\b", _body(c), re.IGNORECASE)
    ]
    disclaims = [
        c for c in clauses
        if re.search(
            r"(?:no|not)\s+(?:obligation|duty)\s+to\s+indemnif|shall\s+have\s+no\s+indemnif|"
            r"disclaims?\s+any\s+(?:obligation|duty)\s+to\s+indemnif",
            _body(c),
            re.IGNORECASE,
        )
    ]
    if promises and disclaims:
        findings.append(
            _finding(
                "conflict:indemnification",
                "high",
                "Indemnity promised in one clause, disclaimed in another",
                (
                    f"'{_heading(promises[0])}' creates an indemnity while "
                    f"'{_heading(disclaims[0])}' disclaims any indemnity obligation."
                ),
                "Remove the disclaimer or narrow it to a specific claim type; the two "
                "positions cannot both stand.",
                promises[0],
                disclaims[0],
            )
        )

    # --- payment: different net terms ---------------------------------------
    payment_clauses = [
        c for c in clauses
        if _category(c) in {"payment_terms", "pricing", "expenses"}
        or _net_days(_body(c))
    ]
    seen_terms: Dict[int, object] = {}
    payment_conflict: Optional[Tuple[int, object, int, object]] = None
    for clause in payment_clauses:
        for value in sorted(_net_days(_body(clause))):
            if not seen_terms:
                seen_terms[value] = clause
                continue
            if value not in seen_terms:
                other_value, other = next(iter(seen_terms.items()))
                payment_conflict = (other_value, other, value, clause)
                break
        if payment_conflict:
            break

    if payment_conflict:
        other_value, other, value, clause = payment_conflict
        findings.append(
            _finding(
                "conflict:payment_terms",
                "medium",
                "Conflicting payment terms",
                (
                    f"'{_heading(other)}' sets Net {other_value} while "
                    f"'{_heading(clause)}' sets Net {value}."
                ),
                "Use a single payment term, or make clear which clause applies to "
                "which invoices or milestone.",
                other,
                clause,
            )
        )

    # --- renewal: automatic renewal vs no automatic renewal -----------------
    renews = [
        c for c in clauses
        if re.search(r"automatic(?:ally)?\s+renew|auto-?renew", _body(c), re.IGNORECASE)
    ]
    no_renew = [
        c for c in clauses
        if re.search(
            r"(?:shall|will)\s+not\s+automatically\s+renew|no\s+automatic\s+renewal|"
            r"does\s+not\s+(?:automatically\s+)?renew",
            _body(c),
            re.IGNORECASE,
        )
    ]
    if renews and no_renew:
        findings.append(
            _finding(
                "conflict:renewal",
                "medium",
                "Automatic renewal contradicted",
                (
                    f"'{_heading(renews[0])}' renews automatically while "
                    f"'{_heading(no_renew[0])}' says the agreement does not renew automatically."
                ),
                "Delete one of the two renewal provisions and confirm the renewal date "
                "with the business owner.",
                renews[0],
                no_renew[0],
            )
        )

    return findings
