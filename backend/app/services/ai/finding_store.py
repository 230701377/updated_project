"""Run the full analysis over a contract's clauses and persist the findings.

This is the single place that decides which findings exist for a contract
version. It combines the four detectors:

* single-clause risks (rules + supervised model + language density);
* cross-clause conflicts;
* missing clauses for the contract type;
* organisation playbook breaches.

Persisting through one function means the upload pipeline and an on-demand
re-scan cannot drift, and human review state (``review_status``) survives a
re-scan: findings whose identity did not change are updated in place instead of
being deleted and re-created.

Finding identity is ``(finding_type, source_page)`` - the same key the detector
deduplication uses.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.models.models import Contract, ContractVersion, RiskFinding, RiskPlaybookPolicy
from app.services import company_policy, risk_playbook
from app.services.ai.conflicts import detect_conflicts
from app.services.ai.missing_clauses import detect_missing_clauses
from app.services.ai.playbook import ensure_default_policies, evaluate_policies, required_requirements
from app.services.ai.risk import RiskHit, detect_risks, overall_risk_score

DETECTOR_VERSION = "hybrid-2.0"
#: Findings produced by the whole-document passes. They are recomputed on
#: every analysis and carry their detector in the prefix.
DOCUMENT_LEVEL_PREFIXES = ("missing_clause:", "conflict:", "playbook:")


def analyze_clauses(
    db: Session,
    contract_type: Optional[str],
    clauses: Sequence,
    include_playbook: bool = True,
    company_role: Optional[str] = None,
    settings: Optional[Dict] = None,
) -> List[RiskHit]:
    """Return every finding for one contract version, without persisting."""
    findings: List[RiskHit] = list(detect_risks(
        list(clauses), company_role=company_role, settings=settings,
    ))
    findings.extend(detect_conflicts(clauses))

    requirements = required_requirements(db, contract_type) if include_playbook else {}
    findings.extend(detect_missing_clauses(clauses, contract_type, requirements or None))

    if include_playbook:
        ensure_default_policies(db)
        findings.extend(evaluate_policies(
            db, contract_type, clauses, company_role=company_role, settings=settings,
        ))
    # Every finding, whatever its source, must carry the three blocks. Findings
    # that map to no policy P1-P8 get the generic review block marked as generic.
    for finding in findings:
        risk_playbook.ensure_blocks(finding)
    if company_role in company_policy.COMPANY_ROLES:
        for finding in findings:
            finding.viewpoint_role = finding.viewpoint_role or company_role

    # Stable ordering: severity first, then evidence strength.
    weights = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    unique: Dict[Tuple[str, int], RiskHit] = {}
    for finding in findings:
        key = (finding.finding_type, finding.source_page or 0)
        existing = unique.get(key)
        if existing is None or finding.confidence > existing.confidence:
            unique[key] = finding
    return sorted(
        unique.values(),
        key=lambda f: (weights.get(f.severity, 0), f.confidence),
        reverse=True,
    )


def persist_findings(
    db: Session,
    contract: Contract,
    version: ContractVersion,
    findings: Sequence[RiskHit],
    clause_rows: Optional[Sequence] = None,
) -> List[RiskFinding]:
    """Upsert findings for a version, preserving review state.

    Findings that already exist for the same ``(finding_type, source_page)`` are
    updated; findings that disappeared are deleted; rows a reviewer already
    confirmed or dismissed keep their review state.
    """
    existing = (
        db.query(RiskFinding)
        .filter(RiskFinding.version_id == version.id)
        .all()
    )
    existing_by_key = {(f.finding_type, f.source_page or 0): f for f in existing}
    seen_keys = set()
    rows: List[RiskFinding] = []
    policy_id_by_name = {
        p.name: p.id for p in db.query(RiskPlaybookPolicy).all()
    }

    for hit in findings:
        key = (hit.finding_type, hit.source_page or 0)
        seen_keys.add(key)
        row = existing_by_key.get(key)
        if row is None:
            row = RiskFinding(
                contract_id=contract.id,
                version_id=version.id,
                finding_type=hit.finding_type,
                severity=hit.severity,
                title=hit.title,
                description=hit.description,
                review_status="open",
            )
            db.add(row)

        row.severity = hit.severity
        row.score_rule = round(hit.score_rule, 3)
        row.score_nlp = round(hit.score_nlp, 3)
        row.score_llm = round(hit.score_llm, 3)
        row.score_total = round(getattr(hit, "score_total", 0.0) or 0.0, 3)
        row.confidence = round(float(getattr(hit, "confidence", 0.0) or 0.0), 3)
        row.title = hit.title
        row.description = hit.description
        row.evidence = hit.evidence
        row.recommendation = hit.recommendation
        row.source_excerpt = hit.source_excerpt
        row.source_page = hit.source_page
        row.detector_version = DETECTOR_VERSION
        row.clause_id = _match_clause_id(hit, clause_rows)
        # Phase 1: three-block data. Legacy hits without the new fields get
        # deterministic file enrichment so every stored finding has blocks.
        row.finding_source = getattr(hit, "finding_source", None) or "rule_match"
        row.policy_key = getattr(hit, "policy_key", None)
        trigger = (risk_playbook.density_trigger_for_finding(hit)
                   if hit.finding_type == risk_playbook.DENSITY_FINDING_TYPE else None)
        policy_file = (
            risk_playbook.policy_by_key(row.policy_key) if row.policy_key
            else risk_playbook.policy_for_finding(hit.finding_type, trigger=trigger)
        )
        if policy_file:
            row.policy_key = row.policy_key or policy_file.get("key")
        row.policy_id = policy_id_by_name.get(policy_file.get("name")) if policy_file else None
        row.clause_evidence = getattr(hit, "clause_evidence", None)
        row.business_impact = getattr(hit, "business_impact", None)
        row.mitigation = getattr(hit, "mitigation", None)
        row.mitigation_steps = getattr(hit, "mitigation_steps", None)
        row.alternative_wording = getattr(hit, "alternative_wording", None)
        row.wording_disclaimer = (
            getattr(hit, "wording_disclaimer", None) or risk_playbook.WORDING_DISCLAIMER
        )
        row.viewpoint_role = (
            getattr(hit, "viewpoint_role", None) or getattr(contract, "company_role", None)
        )
        rows.append(row)

    for key, row in existing_by_key.items():
        if key in seen_keys:
            continue
        # A dismissed finding that no longer reproduces can go; a confirmed,
        # accepted or escalated one is kept so the human decision is not lost.
        if row.review_status in {"confirmed", "corrected", "accepted", "escalated"}:
            continue
        db.delete(row)

    db.flush()
    return rows


def _match_clause_id(hit: RiskHit, clause_rows: Optional[Sequence]) -> Optional[str]:
    if not clause_rows:
        return None
    excerpt = (hit.source_excerpt or "")[:120]
    if not excerpt:
        return None
    probe = excerpt[:60]
    for clause in clause_rows:
        body = getattr(clause, "body", "") or ""
        if probe and probe in body:
            return getattr(clause, "id", None)
    return None


def apply_contract_risk(contract: Contract, findings: Sequence[RiskHit]) -> None:
    score, level = overall_risk_score(list(findings))
    contract.risk_score = score
    contract.risk_level = level
