"""Versioned risk playbook file and per-finding response blocks.

The playbook file ``app/policies/risk_playbook_v1.json`` adds the business side
of each policy: business impact, mitigation steps and draft alternative
wording. It matches the 8 default policies in ``services/ai/playbook.py`` by
policy name, so existing DB rows and policy edits stay valid.

Everything here is deterministic and local: no model, no LLM, no network.
Alternative wordings are suggestions only. Every one carries the label
"Draft, for legal review" and nothing writes them into contract text.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.services.ai.language_triggers import (
    primary_density_trigger,
    trigger_from_evidence,
)

DENSITY_FINDING_TYPE = "high_risk_language_density"
WORDING_DISCLAIMER = "Draft, for legal review"
COMPANY_ROLES = ("supplier", "service_provider", "customer", "purchaser")
FINDING_SOURCES = ("model_prediction", "policy_violation", "rule_match")

#: Generic reviewer block used when a finding does not map to one of P1-P8.
#: It is marked as generic so the reader can tell it apart from a policy
#: mitigation.
GENERIC_BUSINESS_IMPACT = (
    "This finding is not mapped to one of the eight company policies (P1-P8). "
    "A reviewer should decide whether the clause creates a real exposure for our company."
)
GENERIC_MITIGATION_STEPS = [
    "Review this clause with legal counsel and confirm the risk applies to our side of the deal.",
    "If the risk is real, agree a change with the other party before signature.",
    "Record the decision in the finding review status (accept, dismiss or escalate).",
]
GENERIC_MITIGATION = "Generic mitigation: review this clause and agree a change if needed."


def generic_enrichment() -> Dict[str, Any]:
    return {
        "policy_key": None,
        "policy_name": "Generic clause review",
        "business_impact": GENERIC_BUSINESS_IMPACT,
        "mitigation_steps": list(GENERIC_MITIGATION_STEPS),
        "mitigation": GENERIC_MITIGATION,
        "alternative_wordings": [],
        "alternative_wording": None,
        "wording_disclaimer": WORDING_DISCLAIMER,
        "is_generic": True,
    }

PLAYBOOK_PATH = Path(__file__).resolve().parent.parent / "policies" / "risk_playbook_v1.json"
MITIGATION_MAP_PATH = (
    Path(__file__).resolve().parent.parent / "policies" / "mitigation_map_v1.json"
)


@lru_cache(maxsize=4)
def _load_cached(path_str: str) -> Dict[str, Any]:
    with open(path_str, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_playbook(path: Optional[Path] = None) -> Dict[str, Any]:
    return _load_cached(str(path or PLAYBOOK_PATH))


def load_mitigation_map(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load the supplementary finding-to-mitigation map (additive to P1-P8)."""
    return _load_cached(str(path or MITIGATION_MAP_PATH))


def validate_mitigation_map(data: Dict[str, Any]) -> List[str]:
    """Return a list of problems in the supplementary map. Empty means valid."""
    errors: List[str] = []
    core_keys = {p.get("key") for p in (load_playbook().get("policies") or [])}
    policies = data.get("policies") or []
    extra_keys = set()
    for policy in policies:
        key = policy.get("key") or "?"
        if not policy.get("name"):
            errors.append(f"{key}: missing name")
        if not policy.get("business_impact"):
            errors.append(f"{key}: missing business_impact")
        steps = policy.get("mitigation_steps") or []
        if not steps or not all(isinstance(s, str) and s.strip() for s in steps):
            errors.append(f"{key}: missing mitigation_steps")
        wordings = policy.get("alternative_wordings") or []
        if not wordings:
            errors.append(f"{key}: missing alternative_wordings")
        for wording in wordings:
            if not (wording.get("text") or "").strip():
                errors.append(f"{key}: empty alternative_wording text")
            if "legal review" not in (wording.get("disclaimer") or "").lower():
                errors.append(f"{key}: alternative_wording missing legal review disclaimer")
        roles = policy.get("applies_to_company_roles") or []
        if not roles or any(role not in COMPANY_ROLES for role in roles):
            errors.append(f"{key}: invalid applies_to_company_roles")
        if key in core_keys or key in extra_keys:
            errors.append(f"{key}: duplicate policy key")
        extra_keys.add(key)
    for finding_type, key in (data.get("finding_type_map") or {}).items():
        if key not in core_keys and key not in extra_keys:
            errors.append(f"finding_type_map[{finding_type}]: unknown policy key {key}")
    return errors


def validate_playbook(data: Dict[str, Any]) -> List[str]:
    """Return a list of problems. Empty list means the file is valid."""
    errors: List[str] = []
    if not data.get("version"):
        errors.append("missing version")
    policies = data.get("policies") or []
    if len(policies) != 8:
        errors.append(f"expected 8 policies, found {len(policies)}")
    seen_keys, seen_names = set(), set()
    for policy in policies:
        key = policy.get("key") or "?"
        if not policy.get("name"):
            errors.append(f"{key}: missing name")
        if policy.get("name") in seen_names:
            errors.append(f"{key}: duplicate name")
        seen_names.add(policy.get("name"))
        if not policy.get("key"):
            errors.append("policy missing key")
        if policy.get("key") in seen_keys:
            errors.append(f"{key}: duplicate key")
        seen_keys.add(policy.get("key"))
        if not policy.get("business_impact"):
            errors.append(f"{key}: missing business_impact")
        steps = policy.get("mitigation_steps") or []
        if not steps or not all(isinstance(s, str) and s.strip() for s in steps):
            errors.append(f"{key}: missing mitigation_steps")
        wordings = policy.get("alternative_wordings") or []
        if not wordings:
            errors.append(f"{key}: missing alternative_wordings")
        for wording in wordings:
            if not (wording.get("text") or "").strip():
                errors.append(f"{key}: empty alternative_wording text")
            if "legal review" not in (wording.get("disclaimer") or "").lower():
                errors.append(f"{key}: alternative_wording missing legal review disclaimer")
        roles = policy.get("applies_to_company_roles") or []
        if not roles or any(role not in COMPANY_ROLES for role in roles):
            errors.append(f"{key}: invalid applies_to_company_roles")
    return errors


def file_policies() -> List[Dict[str, Any]]:
    return list(load_playbook().get("policies") or [])


def _norm(value: Optional[str]) -> str:
    return str(value or "").strip().lower()


def supplementary_policies() -> List[Dict[str, Any]]:
    return list(load_mitigation_map().get("policies") or [])


def all_file_policies() -> List[Dict[str, Any]]:
    return file_policies() + supplementary_policies()


def policy_by_name(name: Optional[str]) -> Optional[Dict[str, Any]]:
    target = str(name or "").strip()
    for policy in all_file_policies():
        if policy.get("name") == target:
            return policy
    return None


def policy_by_key(key: Optional[str]) -> Optional[Dict[str, Any]]:
    target = str(key or "").strip()
    for policy in all_file_policies():
        if policy.get("key") == target:
            return policy
    return None


def density_trigger_for_finding(finding: Any) -> Optional[str]:
    """Trigger word for a high-risk language density finding.

    First reads the trigger stored in the evidence text (new findings and
    backfilled rows), then falls back to the stored excerpt text so legacy
    rows that already carry the word are still mapped.
    """
    trigger = trigger_from_evidence(getattr(finding, "evidence", None))
    if trigger:
        return trigger
    evidence = getattr(finding, "clause_evidence", None)
    body = ""
    if isinstance(evidence, dict):
        body = evidence.get("text") or ""
    body = body or getattr(finding, "source_excerpt", None) or ""
    return primary_density_trigger(body)


def policy_for_finding(
    finding_type: Optional[str],
    clause_category: Optional[str] = None,
    trigger: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Find the file policy that covers a finding type, with a category fallback."""
    ftype = str(finding_type or "").strip().lower()
    if ftype == DENSITY_FINDING_TYPE:
        # The density finding is a catch-all. It maps by its trigger word
        # (high_risk_language_density:<trigger>). A row with no trigger word
        # from the current lexicons (legacy rows) stays generic.
        trig = _norm(trigger)
        if not trig:
            return None
        alias_key = (load_mitigation_map().get("finding_type_map") or {}).get(
            f"{DENSITY_FINDING_TYPE}:{trig}"
        )
        return policy_by_key(alias_key) if alias_key else None
    # Explicit supplementary alias first (for example conflict:termination_notice -> P6).
    alias_key = (load_mitigation_map().get("finding_type_map") or {}).get(ftype)
    if alias_key:
        aliased = policy_by_key(alias_key)
        if aliased:
            return aliased
    for policy in all_file_policies():
        for candidate in policy.get("finding_types") or []:
            if _norm(candidate) == ftype:
                return policy
    # Fallback by clause category for model predictions whose label differs.
    category = _norm(clause_category)
    if category:
        for policy in all_file_policies():
            if _norm(policy.get("clause_category")) == category and policy.get("requirement") == "prohibited_terms":
                return policy
    return None


def enrichment_for_finding(
    finding_type: Optional[str],
    clause_category: Optional[str] = None,
    trigger: Optional[str] = None,
) -> Dict[str, Any]:
    policy = policy_for_finding(finding_type, clause_category, trigger=trigger)
    if not policy:
        return {}
    return _policy_enrichment(policy)


def enrichment_for_policy_name(name: Optional[str]) -> Dict[str, Any]:
    policy = policy_by_name(name)
    return _policy_enrichment(policy) if policy else {}


def _policy_enrichment(policy: Dict[str, Any]) -> Dict[str, Any]:
    wordings = [
        {
            "text": w.get("text") or "",
            "disclaimer": w.get("disclaimer") or WORDING_DISCLAIMER,
        }
        for w in (policy.get("alternative_wordings") or [])
    ]
    steps = list(policy.get("mitigation_steps") or [])
    return {
        "policy_key": policy.get("key"),
        "policy_name": policy.get("name"),
        "business_impact": policy.get("business_impact"),
        "mitigation_steps": steps,
        "mitigation": " ".join(steps) if steps else None,
        "alternative_wordings": wordings,
        "alternative_wording": wordings[0]["text"] if wordings else None,
        "wording_disclaimer": WORDING_DISCLAIMER,
        "applies_to_company_roles": list(policy.get("applies_to_company_roles") or []),
    }


def enrich_hit(hit, clause_category: Optional[str] = None, claim_policy: bool = False) -> Any:
    """Fill mitigation fields on a RiskHit from the file. Never overwrites values.

    A finding that maps to none of P1-P8 still gets the generic review block,
    marked ``mitigation_generic = True``, so no finding is returned without all
    three reviewer blocks.
    """
    hit_type = getattr(hit, "finding_type", None)
    trigger = density_trigger_for_finding(hit) if hit_type == DENSITY_FINDING_TYPE else None
    mapped = enrichment_for_finding(hit_type, clause_category, trigger=trigger)
    enrichment = mapped or generic_enrichment()
    is_generic = not bool(mapped)
    if claim_policy or not getattr(hit, "policy_key", None):
        if not getattr(hit, "policy_key", None):
            hit.policy_key = enrichment.get("policy_key")
    if not getattr(hit, "business_impact", None):
        hit.business_impact = enrichment.get("business_impact")
    if not getattr(hit, "mitigation", None):
        hit.mitigation = enrichment.get("mitigation")
    if not getattr(hit, "mitigation_steps", None):
        hit.mitigation_steps = enrichment.get("mitigation_steps")
    if not getattr(hit, "alternative_wording", None):
        hit.alternative_wording = enrichment.get("alternative_wording")
    if not getattr(hit, "alternative_wordings", None):
        hit.alternative_wordings = enrichment.get("alternative_wordings")
    if not getattr(hit, "wording_disclaimer", None):
        hit.wording_disclaimer = enrichment.get("wording_disclaimer")
    hit.mitigation_generic = bool(is_generic or getattr(hit, "mitigation_generic", False))
    return hit


def ensure_blocks(hit, clause_category: Optional[str] = None) -> Any:
    """Guarantee all three blocks on any finding (no-op when already complete)."""
    if not getattr(hit, "business_impact", None) or not getattr(hit, "mitigation", None) \
            or not getattr(hit, "mitigation_steps", None):
        return enrich_hit(hit, clause_category)
    return hit


def finding_blocks(finding: Any) -> Dict[str, Any]:
    """Build the API dict for one finding with the three separate blocks.

    Works for both ORM rows and simple test objects. Legacy rows that have no
    mitigation columns yet fall back to the playbook file by finding type, so
    every response still carries all three blocks.
    """
    finding_type = getattr(finding, "finding_type", "") or ""
    clause_id = getattr(finding, "clause_id", None)
    clause_id = str(clause_id) if clause_id else None
    source = getattr(finding, "finding_source", None)
    if not source:
        source = "policy_violation" if finding_type.startswith("playbook:") else "rule_match"

    policy_key = getattr(finding, "policy_key", None)
    policy_name = None
    file_policy = policy_by_key(policy_key) if policy_key else None
    if not file_policy:
        trigger = (density_trigger_for_finding(finding)
                   if finding_type == DENSITY_FINDING_TYPE else None)
        file_policy = policy_for_finding(finding_type, trigger=trigger)
    if file_policy:
        policy_key = policy_key or file_policy.get("key")
        policy_name = file_policy.get("name")
    enrichment = _policy_enrichment(file_policy) if file_policy else {}

    generic = generic_enrichment()
    business_impact = (
        getattr(finding, "business_impact", None)
        or enrichment.get("business_impact")
        or generic["business_impact"]
    )
    mitigation_steps = getattr(finding, "mitigation_steps", None)
    if not mitigation_steps:
        mitigation_steps = enrichment.get("mitigation_steps") or generic["mitigation_steps"]
    mitigation = (
        getattr(finding, "mitigation", None)
        or enrichment.get("mitigation")
        or getattr(finding, "recommendation", None)
        or generic["mitigation"]
    )
    mitigation_is_generic = bool(
        getattr(finding, "mitigation_generic", False) or not file_policy
    )
    alternative_wording = getattr(finding, "alternative_wording", None) or enrichment.get("alternative_wording")
    wordings = getattr(finding, "alternative_wordings", None) or enrichment.get("alternative_wordings") or []
    if alternative_wording and not wordings:
        wordings = [{"text": alternative_wording, "disclaimer": getattr(finding, "wording_disclaimer", None) or WORDING_DISCLAIMER}]
    disclaimer = getattr(finding, "wording_disclaimer", None) or enrichment.get("wording_disclaimer") or WORDING_DISCLAIMER

    evidence = getattr(finding, "clause_evidence", None) or {
        "text": getattr(finding, "source_excerpt", None),
        "page": getattr(finding, "source_page", None),
        "clause_id": clause_id,
        "heading": None,
        "clause_number": None,
        "start_offset": None,
        "end_offset": None,
    }

    is_model = source == "model_prediction"
    model_prediction = (
        {"label": finding_type, "confidence": getattr(finding, "confidence", 0.0)}
        if is_model
        else None
    )
    policy_field = None
    if policy_key or policy_name:
        policy_id = getattr(finding, "policy_id", None)
        policy_field = {
            "id": str(policy_id) if policy_id else None,
            "key": policy_key,
            "name": policy_name,
            "applies_to_company_roles": enrichment.get("applies_to_company_roles") or list(COMPANY_ROLES),
        }

    reviewed_at = getattr(finding, "reviewed_at", None)
    created_at = getattr(finding, "created_at", None)
    return {
        "id": str(getattr(finding, "id", "")),
        "contract_id": str(getattr(finding, "contract_id", "")),
        "version_id": str(getattr(finding, "version_id", "")),
        "clause_id": clause_id,
        "finding_type": finding_type,
        "severity": getattr(finding, "severity", None),
        "title": getattr(finding, "title", None),
        "description": getattr(finding, "description", None),
        "evidence": getattr(finding, "evidence", None),
        "recommendation": getattr(finding, "recommendation", None),
        "source_excerpt": getattr(finding, "source_excerpt", None),
        "source_page": getattr(finding, "source_page", None),
        "score_rule": getattr(finding, "score_rule", 0.0),
        "score_nlp": getattr(finding, "score_nlp", 0.0),
        "score_llm": getattr(finding, "score_llm", 0.0),
        "score_total": getattr(finding, "score_total", 0.0),
        "confidence": getattr(finding, "confidence", 0.0),
        "review_status": getattr(finding, "review_status", "open"),
        "reviewer_comment": getattr(finding, "reviewer_comment", None),
        "reviewed_by": str(getattr(finding, "reviewed_by")) if getattr(finding, "reviewed_by", None) else None,
        "reviewed_at": reviewed_at.isoformat() if hasattr(reviewed_at, "isoformat") else reviewed_at,
        "detector_version": getattr(finding, "detector_version", None),
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
        # Three separate blocks.
        "source": source,
        "model_prediction": model_prediction,
        "model_prediction_reason": None if is_model else "Rule or policy match; not a model prediction.",
        "policy": policy_field,
        "policy_violation": source == "policy_violation",
        "clause_evidence": evidence,
        "business_impact": business_impact,
        "mitigation": mitigation,
        "mitigation_is_generic": mitigation_is_generic,
        "mitigation_steps": list(mitigation_steps or []),
        "alternative_wording": alternative_wording,
        "alternative_wordings": list(wordings or []),
        "wording_disclaimer": disclaimer,
        "viewpoint": getattr(finding, "viewpoint_role", None) or "neutral",
    }


def playbook_file_fields(name: Optional[str]) -> Dict[str, Any]:
    """Read-only playbook file fields merged into a DB policy response."""
    policy = policy_by_name(name)
    if not policy:
        return {}
    enrichment = _policy_enrichment(policy)
    return {
        "policy_key": enrichment["policy_key"],
        "business_impact": enrichment["business_impact"],
        "mitigation_steps": enrichment["mitigation_steps"],
        "alternative_wordings": enrichment["alternative_wordings"],
        "wording_disclaimer": enrichment["wording_disclaimer"],
        "applies_to_company_roles": enrichment["applies_to_company_roles"],
        "finding_types": list(policy.get("finding_types") or []),
    }
