"""Convert a deterministic role packet into a persisted report draft.

The packet (from app.services.role_reviews) already contains the checks,
evidence and role-specific predicted risks. This module turns each check into
a finding with an exact evidence quote and page reference, then adds the
role-relevant risk-engine findings.

Rules enforced here:
- No financial, date or legal value is manufactured. Missing evidence becomes
  "Not specified in the contract."
- Missing clauses and present-but-risky clauses are reported differently:
  a missing clause has no clause evidence; a risky clause has a risk finding.
- Confidence is lower when no source evidence exists, so the UI can flag it
  for manual verification.
- Nothing in the draft can approve or reject a contract.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

RESULT_ORDER = {"fail": 0, "warning": 1, "not_evaluated": 2, "pass": 3}
SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}

# A clause can be present yet still too vague to rely on. This is deliberately
# narrow: it flags explicit placeholder/uncertain wording, not merely short text.
UNCLEAR_LANGUAGE = re.compile(
    r"\b(to be agreed|to be determined|tbd|as mutually agreed|as agreed|reasonable efforts|"
    r"from time to time|sole discretion|as determined by|subject to (?:mutual )?agreement|"
    r"shall be negotiated|not specified)\b",
    re.IGNORECASE,
)


def _money(contract: Any) -> str:
    amount = getattr(contract, "value_amount", None)
    if amount is None:
        return "not recorded"
    currency = getattr(contract, "value_currency", None) or "USD"
    try:
        return f"{currency} {float(amount):,.0f}"
    except Exception:
        return f"{currency} {amount}"


def _date(value: Any) -> str:
    if not value:
        return "not recorded"
    try:
        return value.strftime("%Y-%m-%d")
    except Exception:
        return str(value)[:10]


def _finding_confidence(evidence: Sequence[Dict[str, Any]]) -> float:
    if not evidence:
        return 0.35
    kind = evidence[0].get("kind")
    if kind == "clause":
        return 0.9
    if kind == "risk":
        return 0.82
    if kind in {"metadata", "obligation"}:
        return 0.92
    return 0.6


def _risk_confidence(score_total: Any) -> float:
    try:
        score = float(score_total or 0)
    except Exception:
        score = 0.0
    return round(min(0.95, 0.55 + max(0.0, score) / 10.0), 2)


def _clause_name(check: Dict[str, Any], result: str) -> str:
    for evidence in check.get("evidence", []):
        if evidence.get("kind") == "clause" and evidence.get("label"):
            label = str(evidence["label"])
            if "—" in label:
                return label.split("—", 1)[1].strip() or check["label"]
            return label
    if result in {"fail", "warning", "not_evaluated"}:
        return "Not specified"
    return check["label"]


def _first_clause_id(check: Dict[str, Any]) -> Optional[str]:
    for evidence in check.get("evidence", []):
        if evidence.get("clause_id"):
            return str(evidence["clause_id"])
    return None


def _evidence_text(check: Dict[str, Any]) -> str:
    parts: List[str] = []
    for evidence in check.get("evidence", [])[:2]:
        detail = (evidence.get("detail") or "").strip()
        if detail:
            label = (evidence.get("label") or "Evidence").strip()
            parts.append(f"{label}: {detail}")
    if not parts:
        return "Not specified in the contract."
    return " | ".join(parts)[:1500]


def _check_severity(contract: Any, result: str, evidence: Sequence[Dict[str, Any]]) -> str:
    if result == "fail":
        if str(getattr(contract, "risk_level", "")).lower() == "critical":
            return "critical"
        return "high"
    if result == "warning":
        worst = max(
            (SEVERITY_RANK.get(str(e.get("severity") or "").lower(), 0) for e in evidence),
            default=0,
        )
        return "high" if worst >= 3 else "medium"
    return "low"


def _check_summary(role: str, contract: Any, packet: Dict[str, Any], version_summary: Optional[str]) -> str:
    summary = packet["summary"]
    checks = {c["id"]: c for c in packet["checks"]}
    base = (
        f"{role.replace('_', ' ').title()} AI review evaluated {summary['total']} checks: "
        f"{summary['passed']} passed, {summary['attention']} need attention and "
        f"{summary['failed']} blocking."
    )

    if role == "legal":
        return (
            f"{base} Contract risk is {str(getattr(contract, 'risk_level', 'low')).upper()} "
            f"({round(float(getattr(contract, 'risk_score', 0) or 0))}/100). "
            "Every finding below cites the clause and page it came from."
        )

    if role == "manager":
        purpose = (version_summary or getattr(contract, "description", None) or "").strip()
        purpose_text = (
            f" Document summary: {purpose[:320]}" if purpose else " No document summary is available."
        )
        obligations = checks.get("obligations")
        return (
            f"{base}{purpose_text} Scope check: "
            f"{obligations['finding'] if obligations else 'not evaluated.'}"
        )

    if role == "finance":
        payment = checks.get("payment_terms")
        renewal = checks.get("auto_renewal")
        return (
            f"{base} Contract value is {_money(contract)}; expiration is "
            f"{_date(getattr(contract, 'expiration_date', None))}. Payment terms: "
            f"{payment['finding'] if payment else 'not evaluated.'} Auto-renewal: "
            f"{renewal['finding'] if renewal else 'not evaluated.'}"
        )

    data = checks.get("data_protection")
    security = checks.get("security")
    return (
        f"{base} Data protection: {data['finding'] if data else 'not evaluated.'} "
        f"Security and audit rights: {security['finding'] if security else 'not evaluated.'}"
    )


def _assessment(packet: Dict[str, Any]) -> str:
    summary = packet["summary"]
    if summary["failed"]:
        return (
            f"{summary['failed']} blocking finding(s) require resolution before this contract "
            "should proceed. The reviewer must verify the cited evidence; this report is not "
            "an approval, rejection or legal opinion."
        )
    if summary["attention"]:
        return (
            f"{summary['attention']} finding(s) require reviewer judgement. The automated review "
            "did not detect blocking issues, but this is decision support only and not an approval "
            "or a legal/compliance opinion."
        )
    return (
        "No blocking issues were detected by the automated checks. This is decision support only: "
        "the reviewer must verify all cited evidence before approving, and absence of a finding "
        "does not mean the contract is legally or financially safe."
    )


def _risk_level(contract: Any, findings: Sequence[Dict[str, Any]]) -> str:
    rank = SEVERITY_RANK.get(str(getattr(contract, "risk_level", "low")).lower(), 1)
    for finding in findings:
        if finding["result"] == "fail":
            rank = max(rank, 3)
        elif finding["result"] == "warning":
            rank = max(rank, 2)
    if rank >= 4:
        return "critical"
    if rank >= 3:
        return "high"
    if rank >= 2:
        return "medium"
    return "low"


def build_role_draft(
    contract: Any,
    role: str,
    packet: Dict[str, Any],
    version_summary: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the role report draft. Pure and deterministic."""
    findings: List[Dict[str, Any]] = []
    analysis_ready = bool(packet.get("analysis_ready"))

    for check in packet["checks"]:
        result = {"pass": "pass", "attention": "warning", "fail": "fail"}.get(
            check["status"], "warning"
        )
        if not analysis_ready and not check.get("evidence"):
            result = "not_evaluated"

        evidence = check.get("evidence", [])
        description = check["finding"]
        recommendation = check.get("recommendation") or (
            "No action required." if result == "pass" else "Verify this area manually."
        )

        # Distinguish a missing clause (no evidence) from a clause that exists
        # but uses placeholder/uncertain wording. Both need attention, but the
        # reviewer must be able to tell which situation they are looking at.
        if result == "pass":
            unclear = next(
                (
                    item
                    for item in evidence
                    if item.get("kind") == "clause"
                    and UNCLEAR_LANGUAGE.search(item.get("detail") or "")
                ),
                None,
            )
            if unclear:
                result = "warning"
                description = (
                    "The clause is present, but its wording is unclear and should be "
                    f"verified: \"{(unclear.get('detail') or '')[:240]}\". {description}"
                )
                recommendation = (
                    "Clarify the vague wording and confirm the exact obligation, period or "
                    "condition before relying on this clause."
                )

        findings.append(
            {
                "finding_key": f"check:{check['id']}",
                "finding_type": f"check.{check['id']}",
                "clause_name": _clause_name(check, result),
                "severity": _check_severity(contract, result, evidence),
                "result": result,
                "description": description,
                "evidence_text": _evidence_text(check),
                "page_number": next(
                    (e.get("page") for e in evidence if e.get("page") is not None), None
                ),
                "confidence": _finding_confidence(evidence),
                "recommendation": recommendation,
                "source_clause_id": _first_clause_id(check),
            }
        )

    seen_risk_keys = set()
    for risk in packet.get("focus_risks", []):
        page = risk.get("source_page")
        key = f"risk:{risk.get('finding_type') or 'risk'}:{page or 0}"
        if key in seen_risk_keys:
            continue
        seen_risk_keys.add(key)
        result = "fail" if risk.get("severity") == "critical" else "warning"
        findings.append(
            {
                "finding_key": key,
                "finding_type": f"risk.{risk.get('finding_type') or 'unknown'}",
                "clause_name": risk.get("title") or "Risk finding",
                "severity": risk.get("severity") or "medium",
                "result": result,
                "description": risk.get("description") or risk.get("title") or "",
                "evidence_text": (risk.get("source_excerpt") or "").strip()
                or "Exact supporting text is not available for this finding.",
                "page_number": page,
                "confidence": _risk_confidence(risk.get("score_total")),
                "recommendation": risk.get("recommendation")
                or "Review this risk and decide whether to negotiate or accept it.",
                "source_clause_id": None,
            }
        )

    findings.sort(key=lambda f: (RESULT_ORDER.get(f["result"], 4), -f["confidence"]))
    confidence = (
        round(sum(f["confidence"] for f in findings) / len(findings), 2) if findings else 0.0
    )

    return {
        "overall_assessment": _assessment(packet),
        "risk_level": _risk_level(contract, findings),
        "summary": _check_summary(role, contract, packet, version_summary),
        "confidence": confidence,
        "findings": findings,
    }
