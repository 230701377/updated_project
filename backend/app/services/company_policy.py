"""Company viewpoint, policy settings and deterministic side-aware severity.

Company roles (supplier, service_provider, customer, purchaser) are data
attributes. They never grant or deny login or route access. They change how a
policy finding is read from our company's side of the deal.

All logic here is deterministic and local: no model, no LLM, no network.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Sequence, Tuple

COMPANY_ROLES = ("supplier", "service_provider", "customer", "purchaser")
SUPPLIER_ROLES = {"supplier", "service_provider"}
BUYER_ROLES = {"customer", "purchaser"}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "max_payment_days": 45,
    "liability_cap_months": 12,
    "liability_cap_multiplier": 1.0,
    "allow_fraud_carveout": True,
}

SETTING_LIMITS = {
    "max_payment_days": (1, 180),
    "liability_cap_months": (1, 36),
    "liability_cap_multiplier": (0.1, 10.0),
}


def merge_settings(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return complete settings, with defaults for keys that are absent."""
    merged = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        for key in merged:
            if key in raw and raw[key] is not None:
                merged[key] = raw[key]
    return merged


def validate_settings_patch(payload: Dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key, value in payload.items():
        if key not in DEFAULT_SETTINGS:
            errors.append(f"unknown setting '{key}'")
            continue
        if key == "allow_fraud_carveout":
            if not isinstance(value, bool):
                errors.append("allow_fraud_carveout must be true or false")
            continue
        low, high = SETTING_LIMITS[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"{key} must be a number")
            continue
        if value < low or value > high:
            errors.append(f"{key} must be between {low} and {high}")
        if key in {"max_payment_days", "liability_cap_months"} and int(value) != value:
            errors.append(f"{key} must be a whole number")
    return errors


def validate_company_role(role: Optional[str]) -> bool:
    return role in COMPANY_ROLES


# ---------------------------------------------------------------------------
# Paid-side helpers
# ---------------------------------------------------------------------------

_SUPPLIER_SIDE_TOKENS = (
    "service provider", "supplier", "vendor", "contractor", "seller",
    "licensor", "provider",
)
_BUYER_SIDE_TOKENS = (
    "purchaser", "customer", "buyer", "client", "licensee", "company", "us", "we",
)

_PARTY_PATTERN = re.compile(
    r"\b(" + "|".join(re.escape(t) for t in _SUPPLIER_SIDE_TOKENS + _BUYER_SIDE_TOKENS) + r")\b",
    re.IGNORECASE,
)


def _role_side(company_role: Optional[str]) -> Optional[str]:
    if company_role in SUPPLIER_ROLES:
        return "supplier_side"
    if company_role in BUYER_ROLES:
        return "buyer_side"
    return None


def _token_side(token: str) -> str:
    token = token.lower()
    return "supplier_side" if token in _SUPPLIER_SIDE_TOKENS else "buyer_side"


def _party_side_before(text: str, end: int) -> Optional[str]:
    """Find the party named closest before a span (the actor of the clause)."""
    prefix = text[max(0, end - 120):end]
    matches = list(_PARTY_PATTERN.finditer(prefix))
    if not matches:
        return None
    return _token_side(matches[-1].group(1))


# ---------------------------------------------------------------------------
# Liability (P1): who bears the uncapped exposure?
# ---------------------------------------------------------------------------

_LIABILITY_SUBJECT = re.compile(
    r"\b(?:the\s+)?(" + "|".join(re.escape(t) for t in _SUPPLIER_SIDE_TOKENS + _BUYER_SIDE_TOKENS) + r")"
    r"(?:'s)?\s+(?:aggregate\s+)?liability\b",
    re.IGNORECASE,
)
_LIABILITY_ACTOR = re.compile(
    r"\b(?:the\s+)?(" + "|".join(re.escape(t) for t in _SUPPLIER_SIDE_TOKENS + _BUYER_SIDE_TOKENS) + r")"
    r"\s+(?:shall|will|may)?\s*(?:have|bear|accept|assume)\s+unlimited liability\b",
    re.IGNORECASE,
)


def liability_bearer(text: str) -> Optional[str]:
    for pattern in (_LIABILITY_ACTOR, _LIABILITY_SUBJECT):
        match = pattern.search(text or "")
        if match:
            return _token_side(match.group(1))
    return None


def liability_severity(text: str, company_role: str) -> str:
    """High/critical when our company bears the cap, low when it protects us."""
    own_side = _role_side(company_role)
    bearer = liability_bearer(text)
    if own_side and bearer and bearer != own_side:
        # The other party bears the uncapped exposure; this protects our side.
        return "low"
    return "critical"


# ---------------------------------------------------------------------------
# Payment terms (P4): days above the company limit
# ---------------------------------------------------------------------------

_WORD_DAYS = {
    "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty": 40, "forty-five": 45, "forty five": 45, "sixty": 60,
    "seventy-five": 75, "ninety": 90,
}


def payment_days(text: str) -> Optional[int]:
    body = text or ""
    match = re.search(r"\bnet\s*[- ]?(\d{1,3})\b", body, re.IGNORECASE)
    if match:
        return int(match.group(1))
    match = re.search(
        r"\bwithin\s+(\d{1,3})(?:\s*\(\s*\d{1,3}\s*\))?\s+(?:calendar\s+|business\s+)?days\b",
        body, re.IGNORECASE,
    )
    if match:
        return int(match.group(1))
    for word, days in _WORD_DAYS.items():
        if re.search(
            r"\bwithin\s+" + re.escape(word) + r"(?:\s*\(\s*\d{1,3}\s*\))?\s+days\b",
            body, re.IGNORECASE,
        ):
            return days
    return None


def payment_severity(text: str, company_role: str, settings: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Severity for long payment terms, or None when within the limit."""
    days = payment_days(text)
    if days is None:
        return "medium"
    limit = int(merge_settings(settings)["max_payment_days"])
    if days <= limit:
        return None
    return "high" if company_role in SUPPLIER_ROLES else "medium"


# ---------------------------------------------------------------------------
# Termination for convenience (P6): who holds the right?
# ---------------------------------------------------------------------------

_TERMINATION_ACTOR = re.compile(
    r"\b(?:the\s+)?(" + "|".join(re.escape(t) for t in _SUPPLIER_SIDE_TOKENS + _BUYER_SIDE_TOKENS) + r")"
    r"\s+(?:may|can)\s+terminate\b[^.]{0,100}?\b(?:for convenience|at any time|without cause)\b",
    re.IGNORECASE,
)


def termination_holder(text: str) -> Optional[str]:
    match = _TERMINATION_ACTOR.search(text or "")
    if not match:
        return None
    return _token_side(match.group(1))


def termination_severity(text: str, company_role: str) -> str:
    """Low when our company holds the termination right; high when the other side does."""
    own_side = _role_side(company_role)
    holder = termination_holder(text)
    if own_side and holder and holder == own_side:
        return "low"
    return "high"


# ---------------------------------------------------------------------------
# Combined adjustment for one finding
# ---------------------------------------------------------------------------

LIABILITY_FINDING_TYPES = {
    "unlimited_liability",
    "uncapped_damages",
    "liability_uncapped_structured",
    "liability_cap_conflict",
}
TERMINATION_FINDING_TYPES = {"unilateral_termination"}


def side_aware_severity(
    finding_type: Optional[str],
    clause_text: Optional[str],
    company_role: Optional[str],
    settings: Optional[Dict[str, Any]] = None,
    policy_key: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Return ``(severity, viewpoint)`` for a finding from one company role.

    With no company role the original severity is kept and no viewpoint is
    claimed, so existing behaviour stays the same. Callers pass the original
    severity through when this helper returns ``None`` for the severity.
    """
    if company_role not in COMPANY_ROLES:
        return None, None
    text = clause_text or ""
    key = policy_key
    if not key:
        for candidate, ftypes in (
            ("P1", LIABILITY_FINDING_TYPES),
            ("P6", TERMINATION_FINDING_TYPES),
        ):
            if finding_type in ftypes:
                key = candidate
                break

    if key == "P1" or finding_type in LIABILITY_FINDING_TYPES:
        return liability_severity(text, company_role), company_role
    if key == "P6" or finding_type in TERMINATION_FINDING_TYPES:
        return termination_severity(text, company_role), company_role
    if key == "P4" and finding_type not in {"missing_clause:payment_terms"}:
        severity = payment_severity(text, company_role, settings)
        return severity, company_role
    return None, company_role


def policy_applies_to_role(policy_roles: Sequence[str], company_role: Optional[str]) -> bool:
    if not policy_roles:
        return True
    if company_role in COMPANY_ROLES:
        return company_role in policy_roles
    return True
