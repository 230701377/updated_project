"""
Hybrid risk detection.

Three signals are combined per finding:
1. Rule-based: deterministic regex/keyword patterns that flag known risky
   constructs (e.g. unlimited liability, unilateral termination, broad IP
   assignment, missing data-protection language).
2. NLP: sentence-level scoring using lexicon overlap with risk lexicons,
   ambiguity markers, and clause category heuristics.
3. LLM (optional): when an LLM API key is configured, an extra signal is
   added. Otherwise the score is renormalized across the two available
   signals.

Every finding carries:
- a citation (clause id and page) so it can be traced back to the source
- a textual evidence excerpt and recommendation
- explicit scores from each detector so the total is explainable.
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from app.services.ai.embeddings import encode
from app.services.ai.language_triggers import (
    AMBIGUITY_LEXICON,
    HIGH_RISK_LEXICON,
    MEDIUM_RISK_LEXICON,
    primary_density_trigger,
)
from app.services.ai.llm import sanitize
from app.services.ai.ml_risk_engine import get_ml_risk_engine
from app.services import company_policy, risk_playbook
from app.services.ai.risk_signals import (
    has_exception,
    has_liability_cap,
    is_mutual,
    is_mutual_indemnity,
    is_protective_category,
    states_unlimited_liability,
)


# Rule-based risk patterns: (finding_type, severity, regex, evidence_substr, recommendation)
RULES: List[Tuple[str, str, re.Pattern, str, str]] = [
    ("unlimited_liability", "critical", re.compile(
        r"(unlimited liability|without limit(?:ation)? of liability|no limitation of liability|liability .* (unlimited|uncapped))",
        re.IGNORECASE),
     "Unlimited liability exposure",
     "Negotiate a liability cap tied to fees paid in the trailing 12 months."),

    ("broad_indemnification", "high", re.compile(
        r"(indemnify.*?(all|any|every).*?(loss|damage|claim|liability))",
        re.IGNORECASE),
     "Broad indemnification obligation",
     "Limit indemnification to third-party IP claims and to losses caused by the indemnifying party."),

    # The window may be written "thirty (30) days"; the earlier pattern only
    # accepted "thirty days" or "30-day" and missed the parenthetical form.
    ("auto_renewal_short_notice", "high", re.compile(
        r"automatic(ally)? renew.*?\b(?:thirty|30|forty[- ]five|45)\b\s*"
        r"(?:\(\s*\d+\s*\)\s*)?[- ]?day",
        re.IGNORECASE),
     "Auto-renewal with short opt-out window",
     "Extend the non-renewal notice period to at least 60 days."),

    ("missing_data_protection", "high", re.compile(
        r"(no reference to|does not address|omits) (personal data|gdpr|ccpa|data protection)",
        re.IGNORECASE),
     "No data-protection commitments",
     "Add GDPR/CCPA-aligned data processing terms, including breach notification timelines."),

    ("unilateral_termination", "medium", re.compile(
        r"(may terminate this agreement (immediately|at any time|without cause))",
        re.IGNORECASE),
     "Unilateral termination right",
     "Limit immediate termination to material breach and add cure periods."),

    ("ip_assignment_employee", "high", re.compile(
        r"(assigns? all (intellectual property|inventions|works)|present assignment of all)",
        re.IGNORECASE),
     "Present assignment of all IP",
     "Ensure assignment is limited to work product within scope and respects pre-existing IP."),

    # "exclusively without additional compensation" has no word between the
    # two phrases, so the old "exclusive ... without" pattern never matched it.
    ("exclusivity_without_compensation", "medium", re.compile(
        r"exclusive(?:ly)?\b[^.]{0,80}?\b(?:without|free of)\s+(?:additional|extra)\s+"
        r"(?:compensation|consideration)",
        re.IGNORECASE),
     "Exclusivity without compensation",
     "Tie exclusivity to minimum volume commitments or incremental fees."),

    ("audit_rights_unlimited", "medium", re.compile(
        r"audit .* (at any time|unlimited|without (prior )?notice)",
        re.IGNORECASE),
     "Unlimited audit rights",
     "Limit audits to once per year with reasonable prior notice and during business hours."),

    # Amounts are written with thousands separators ("$1,000,000"), which the
    # old \d{6,} did not accept.
    ("liquidated_damages_excessive", "high", re.compile(
        r"liquidated damages\b[^.]{0,60}?(?:in excess of|greater than)\s*"
        r"(?:usd|us\$|\$)?\s*(?:\d{1,3}(?:,\d{3})+|\d{6,})",
        re.IGNORECASE),
     "Excessive liquidated damages",
     "Benchmark liquidated damages against actual anticipated harm and statutory limits."),

    ("short_payment_terms", "medium", re.compile(
        r"net\s*(5|7|10)(?!\d)",
        re.IGNORECASE),
     "Short payment terms",
     "Negotiate Net 30 or longer with discount options for early payment."),

    ("missing_limitation_of_liability", "medium", re.compile(
        r"(no|without) (limitation of liability|liability cap)",
        re.IGNORECASE),
     "No liability cap",
     "Insert a mutual liability cap tied to fees paid."),

    ("foreign_jurisdiction", "low", re.compile(
        r"governed by the laws of (china|russia|iran|north korea)",
        re.IGNORECASE),
     "Foreign governing law",
     "Consider implications of cross-border enforcement and sanctions."),

    ("perpetual_license", "medium", re.compile(
        r"(perpetual|irrevocable) license",
        re.IGNORECASE),
     "Perpetual or irrevocable license",
     "Ensure license is non-exclusive, revocable for cause, or paid-up if perpetual."),

    ("non_compete_overbroad", "high", re.compile(
        r"non[- ]compete.*?(worldwide|globally|unlimited (geographic|territory))",
        re.IGNORECASE),
     "Overbroad non-compete",
     "Limit geographic scope, duration (≤12 months) and industry."),

    ("assignment_without_consent", "medium", re.compile(
        r"may assign .* without (the )?(prior )?(written )?consent",
        re.IGNORECASE),
     "Assignment without consent",
     "Require written consent, with carveouts for affiliates and M&A."),

    ("waiver_of_jury_trial", "low", re.compile(
        r"waive.*?(jury|jury trial)",
        re.IGNORECASE),
     "Waiver of jury trial",
     "Review enforceability in the governing jurisdiction."),

    ("uncapped_damages", "critical", re.compile(
        r"damages .* (uncapped|without cap|no limit)",
        re.IGNORECASE),
     "Uncapped damages",
     "Insert a mutual liability cap with carve-outs only for confidentiality and IP infringement."),

    ("ip_warranty_missing", "medium", re.compile(
        r"(no warranty|does not warrant) (non[- ]infringement|that the .* does not infringe)",
        re.IGNORECASE),
     "Missing IP non-infringement warranty",
     "Require supplier IP non-infringement warranty with indemnity."),

    ("force_majeure_overbroad", "low", re.compile(
        r"force majeure .* (any cause|any reason|at its sole discretion)",
        re.IGNORECASE),
     "Overbroad force majeure",
     "Tighten definition to events beyond reasonable control with notice obligations."),

    ("service_level_missing", "medium", re.compile(
        r"(no (service level|sla)|without (a )?service level)",
        re.IGNORECASE),
     "No SLA defined",
     "Add SLA with measurable metrics and remedy credits."),
]


# Risk lexicons for NLP scoring.
#
# These deliberately contain only language that is unusual in standard drafting.
# The previous version listed "governing law", "notice", "confidential",
# "audit" and "jurisdiction" as medium risk, which made every well-drafted
# contract produce a "high-risk language density" finding. Ordinary protective
# drafting is not a risk signal; see ``risk_signals.PROTECTIVE_CATEGORIES``.
# The three lexicons and the trigger helper live in language_triggers.py so
# the mitigation map can name the trigger word without importing this module.
# They are re-exported here for existing callers.


SEVERITY_WEIGHTS = {"low": 1.0, "medium": 2.0, "high": 3.0, "critical": 4.0}


@dataclass
class RiskHit:
    finding_type: str
    severity: str
    score_rule: float
    score_nlp: float
    score_llm: float
    title: str
    description: str
    evidence: str
    recommendation: str
    source_excerpt: str
    source_page: Optional[int]
    # How strong the *evidence* for this finding is (0-1). Deliberately separate
    # from ``severity``: a clause can be a certain finding that is merely
    # low-severity, and it can be an uncertain finding whose worst case is
    # critical. The UI shows the two as different columns.
    confidence: float = 0.75
    # Phase 1: three-block reviewer data. Defaults keep older constructors valid.
    finding_source: str = "rule_match"
    policy_key: Optional[str] = None
    clause_evidence: Optional[Dict] = None
    business_impact: Optional[str] = None
    mitigation: Optional[str] = None
    mitigation_steps: Optional[List[str]] = None
    alternative_wording: Optional[str] = None
    alternative_wordings: Optional[List[Dict]] = None
    wording_disclaimer: Optional[str] = None
    # Phase 2: the company role this finding is read from.
    viewpoint_role: Optional[str] = None
    # Task I: True when the mitigation is the generic "review this clause" block
    # rather than a mapping to one of P1-P8.
    mitigation_generic: bool = False


def _clause_evidence(body: str, span: Tuple[int, int], clause: Dict) -> Dict:
    start, end = span
    return {
        "text": body[max(0, start):min(len(body), end)].strip() or body[:320],
        "page": clause.get("page_number"),
        "clause_id": clause.get("id"),
        "heading": clause.get("heading"),
        "clause_number": clause.get("clause_number"),
        "start_offset": start,
        "end_offset": end,
    }


def _evidence_snippet(text: str, span: Tuple[int, int], radius: int = 220) -> str:
    s, e = span
    start = max(0, s - radius)
    end = min(len(text), e + radius)
    return text[start:end].strip()


def _should_suppress(finding_type: str, body: str, category: Optional[str] = None) -> bool:
    """Read the clause for negation, caps and mutuality before flagging it.

    A regex that fires on the *words* of a protective clause is a false
    positive; this is where those are removed. Each branch documents the legal
    reading it implements.
    """
    text = body or ""

    if finding_type in {"unlimited_liability", "uncapped_damages"}:
        # Only an affirmative statement of unlimited exposure is a finding.
        # "liability shall not exceed fees" and "except for the cap" are the
        # opposite, and are the exact clauses the earlier detector flagged.
        return not states_unlimited_liability(text)

    if finding_type == "missing_limitation_of_liability":
        # The clause says there is no cap; it is only wrong if a cap exists
        # elsewhere in the same clause or the phrase is a carve-out.
        return has_liability_cap(text) or has_exception(text)

    if finding_type == "broad_indemnification":
        # Mutual indemnities are the balanced form, not a one-sided risk.
        return is_mutual_indemnity(text)

    if finding_type == "unilateral_termination":
        # "either party may terminate" is a bilateral right.
        return is_mutual(text)

    if finding_type == "assignment_without_consent":
        # "neither party may assign without consent" is the protective form.
        return bool(
            re.search(r"(?:shall|may|will) not\s+assign", text, re.IGNORECASE)
            or re.search(r"neither party may assign", text, re.IGNORECASE)
        )

    if finding_type == "perpetual_license":
        # A perpetual, non-exclusive, royalty-free licence is ordinary.
        return bool(
            re.search(r"non-?exclusive", text, re.IGNORECASE)
            and re.search(r"royalty-?free", text, re.IGNORECASE)
        )

    if finding_type in {"excessive_damages", "liquidated_damages_excessive"}:
        # A capped liquidated-damages figure is a negotiated remedy, not an
        # excessive one. The rule pattern already requires an amount; this
        # guard covers ML predictions and the capped wording.
        return bool(
            has_liability_cap(text)
            and not re.search(r"in excess of|greater than", text, re.IGNORECASE)
        )

    if finding_type == "high_risk_language_density":
        if is_protective_category(category):
            return True
        if has_liability_cap(text):
            return True
        # The lexicon contains "unlimited", so a clause that negates unlimited
        # liability scores as risky language. It is the opposite reading.
        if re.search(r"\b(?:neither|no)\b[^.]{0,80}\b(?:unlimited|uncapped)\b", text,
                     re.IGNORECASE):
            return True
        if re.search(r"\b(?:shall|will|may) not\b[^.]{0,80}\b(?:exceed|unlimited|uncapped)\b",
                     text, re.IGNORECASE):
            return True
        return False

    return False


def _rule_findings(clauses: List[Dict]) -> List[RiskHit]:
    findings: List[RiskHit] = []
    for c in clauses:
        body = c["body"]
        page = c.get("page_number")
        category = c.get("category")
        for ftype, sev, pat, title, rec in RULES:
            m = pat.search(body)
            if m and _should_suppress(ftype, body, category):
                continue
            if m:
                hit = RiskHit(
                    finding_type=ftype,
                    severity=sev,
                    score_rule=SEVERITY_WEIGHTS[sev] * 1.5,
                    score_nlp=0.0,
                    score_llm=0.0,
                    title=title,
                    description=(
                        f"A clause in '{c.get('heading') or c.get('clause_number') or 'Document'}' "
                        f"matches the pattern for '{title}'."
                    ),
                    evidence=f"Matched pattern: /{pat.pattern}/",
                    recommendation=rec,
                    source_excerpt=_evidence_snippet(body, m.span()),
                    source_page=page,
                    confidence=0.9 if len(m.group(0)) >= 20 else 0.72,
                    finding_source="rule_match",
                    clause_evidence=_clause_evidence(body, m.span(), c),
                )
                findings.append(risk_playbook.enrich_hit(hit, category))
    return findings


def _nlp_score(body: str) -> float:
    """Risk-bearing language density, per 100 words.

    Returns 0 when no high-risk term occurs: ordinary legal vocabulary is not a
    risk signal no matter how much of it a clause contains.
    """
    if not body:
        return 0.0
    text = body.lower()
    high_hits = sum(1 for term in HIGH_RISK_LEXICON if term in text)
    if high_hits == 0:
        return 0.0
    medium_hits = sum(1 for term in MEDIUM_RISK_LEXICON if term in text)
    ambiguity = sum(text.count(w) for w in AMBIGUITY_LEXICON)
    hundreds = max(1.0, len(text.split()) / 100.0)
    density = (high_hits * 3.0 + medium_hits * 1.0 + ambiguity * 0.3) / hundreds
    return min(4.0, density)


def _ml_findings(clauses: List[Dict], rule_findings: List[RiskHit]) -> List[RiskHit]:
    """Identify high-accuracy risks using the Machine Learning Risk Engine."""
    ml_engine = get_ml_risk_engine()
    rule_map = {(f.finding_type, f.source_page): f for f in rule_findings}
    ml_findings: List[RiskHit] = []

    for c in clauses:
        body = c.get("body", "")
        if not body or len(body.strip()) < 15:
            continue
        page = c.get("page_number")

        pred = ml_engine.predict_clause(body)
        if not pred:
            continue

        # The ML model has its own label names and its own blind spots. Apply
        # the same reading guards the rules use, so a capped clause cannot be
        # reported as "excessive damages" by one path while the other path
        # correctly sees the cap. Also drop a prediction that repeats an
        # exposure the rule layer already named under another label (for
        # example "ip_assignment" next to "ip_assignment_employee").
        if _should_suppress(pred.finding_type, body, c.get("category")):
            continue
        pred_tokens = {t for t in re.split(r"[^a-z]+", pred.finding_type.lower()) if t}
        duplicate = False
        for other in rule_findings:
            if other.source_page != page:
                continue
            other_tokens = {t for t in re.split(r"[^a-z]+", other.finding_type.lower()) if t}
            if len(pred_tokens & other_tokens) >= 2:
                duplicate = True
                break
        if duplicate:
            continue

        # If a rule already flagged this exact finding type on this page, augment it with ML confirmation
        existing = rule_map.get((pred.finding_type, page))
        if existing:
            existing.score_nlp = max(existing.score_nlp, pred.score_ml)
            existing.evidence = (
                f"{existing.evidence} | [ML Confirmed: {pred.confidence * 100:.1f}% confidence "
                f"via signals: {', '.join(repr(s) for s in pred.key_features[:3])}]"
            )
            continue

        # Otherwise, add ML-originated finding
        excerpt = _evidence_snippet(body, (0, min(len(body), 320)))
        hit = RiskHit(
            finding_type=pred.finding_type,
            severity=pred.severity,
            score_rule=0.0,
            score_nlp=pred.score_ml,
            score_llm=0.0,
            title=pred.title,
            description=pred.description,
            evidence=f"[ML Detection · {pred.confidence * 100:.1f}% confidence] Predictive signals: {', '.join(repr(s) for s in pred.key_features)}",
            recommendation=pred.recommendation,
            source_excerpt=excerpt,
            source_page=page,
            confidence=round(float(pred.confidence), 3),
            finding_source="model_prediction",
            clause_evidence=_clause_evidence(body, (0, min(len(body), 320)), c),
        )
        ml_findings.append(risk_playbook.enrich_hit(hit, c.get("category")))

    return ml_findings


def _aggregate_nlp_findings(clauses: List[Dict], existing_findings: List[RiskHit]) -> List[RiskHit]:
    """Add NLP-signal findings for high-risk clauses that rules & ML didn't already flag."""
    flagged_keys = {(f.finding_type, f.source_page) for f in existing_findings}
    # A vague density score adds nothing to a clause that already has a named
    # finding; it only adds a false positive to the count.
    pages_with_specific = {
        f.source_page for f in existing_findings
        if f.finding_type != "high_risk_language_density"
    }
    nlp_findings: List[RiskHit] = []
    for c in clauses:
        body = c.get("body", "")
        category = c.get("category")
        score = _nlp_score(body)
        if score >= 2.0 and not _should_suppress("high_risk_language_density", body, category):
            page = c.get("page_number")
            key = ("nlp_risk_density", page)
            if key in flagged_keys or page in pages_with_specific:
                continue
            if score >= 3.0:
                sev = "high"
            elif score >= 2.0:
                sev = "medium"
            else:
                sev = "low"
            excerpt = body[:400]
            # Name the trigger word in the explanation. The trigger does not
            # change the type, severity or score; the mitigation map uses it
            # to pick a policy (high_risk_language_density:<trigger>).
            trigger = primary_density_trigger(body)
            trigger_note = f" Trigger word: {trigger}." if trigger else ""
            evidence_note = f"; trigger: {trigger}" if trigger else ""
            hit = RiskHit(
                finding_type="high_risk_language_density",
                severity=sev,
                score_rule=0.0,
                score_nlp=score * 1.0,
                score_llm=0.0,
                title="High-risk language density",
                description=(
                    f"Clause '{c.get('heading') or c.get('clause_number') or 'Document'}' "
                    f"contains an unusually high density of risk-laden language."
                    f"{trigger_note}"
                ),
                evidence=f"NLP density score: {score:.2f}{evidence_note}",
                recommendation="Review with Legal; consider redrafting to use neutral, specific language.",
                source_excerpt=excerpt,
                source_page=page,
                confidence=round(min(1.0, score / 4.0), 3),
                finding_source="rule_match",
                clause_evidence=_clause_evidence(body, (0, min(len(body), 400)), c),
            )
            nlp_findings.append(risk_playbook.enrich_hit(hit, category))
    return nlp_findings


def _combine(findings: List[RiskHit]) -> List[RiskHit]:
    """Combine findings: keep distinct (type, page); merge scores if duplicated."""
    seen: Dict[Tuple[str, int], RiskHit] = {}
    for f in findings:
        key = (f.finding_type, f.source_page or 0)
        if key in seen:
            prev = seen[key]
            prev.score_rule = max(prev.score_rule, f.score_rule)
            prev.score_nlp = max(prev.score_nlp, f.score_nlp)
            prev.score_llm = max(prev.score_llm, f.score_llm)
        else:
            seen[key] = f
    out = list(seen.values())
    for f in out:
        if f.score_llm > 0:
            f.score_total = round(
                (min(4.0, f.score_rule) * 0.40 +
                 min(4.0, f.score_nlp) * 0.40 +
                 min(4.0, f.score_llm) * 0.20),
                2,
            )
        else:
            f.score_total = round(
                (min(4.0, f.score_rule) * 0.45 +
                 min(4.0, f.score_nlp) * 0.55),
                2,
            )
    out.sort(key=lambda x: (x.score_total, x.severity), reverse=True)
    return out


def _liability_analyzer_enabled() -> bool:
    import os

    return os.environ.get("FEATURE_LIABILITY_ANALYZER", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _clause_text_for(hit: RiskHit, clauses: List[Dict]) -> str:
    snippet = (hit.source_excerpt or "")[:60]
    same_page = [
        c for c in clauses
        if hit.source_page is None or c.get("page_number") == hit.source_page
    ]
    if snippet:
        for c in same_page:
            body = c.get("body") or ""
            if snippet in body:
                return body
    if len(same_page) == 1:
        return same_page[0].get("body") or ""
    return hit.source_excerpt or ""


def detect_risks(
    clauses: List[Dict],
    llm_findings: Optional[List[RiskHit]] = None,
    company_role: Optional[str] = None,
    settings: Optional[Dict] = None,
) -> List[RiskHit]:
    for extra in (llm_findings or []):
        if getattr(extra, "finding_source", "rule_match") == "rule_match":
            extra.finding_source = "model_prediction"
    rule = _rule_findings(clauses)
    ml = _ml_findings(clauses, rule)
    nlp = _aggregate_nlp_findings(clauses, rule + ml)
    all_findings = _combine(rule + ml + nlp + (llm_findings or []))
    # Experimental structured liability reading (off by default). It only adds
    # or removes liability findings; every other finding is left untouched.
    if _liability_analyzer_enabled():
        try:
            from app.services.ai.liability import enrich_liability_findings

            all_findings = _combine(enrich_liability_findings(all_findings, clauses))
        except Exception:  # an experiment must not break the served detector
            pass
    # Phase 2: apply the company viewpoint. With no company role this is a
    # no-op, so existing behaviour stays the same.
    if company_role in company_policy.COMPANY_ROLES:
        for finding in all_findings:
            text = _clause_text_for(finding, clauses)
            new_severity, viewpoint = company_policy.side_aware_severity(
                finding.finding_type, text, company_role, settings,
                policy_key=finding.policy_key,
            )
            if new_severity:
                finding.severity = new_severity
            finding.viewpoint_role = viewpoint or company_role
    return all_findings


def severity_counts(findings: List[RiskHit]) -> Dict[str, int]:
    out = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    for f in findings:
        out[f.severity] = out.get(f.severity, 0) + 1
    return out


def overall_risk_score(findings: List[RiskHit]) -> Tuple[float, str]:
    """Return a 0-100 score and a label."""
    if not findings:
        return 0.0, "low"
    weights = {"critical": 25, "high": 15, "medium": 7, "low": 2}
    total = sum(weights.get(f.severity, 1) for f in findings)
    score = min(100.0, total)
    if score >= 60:
        level = "critical"
    elif score >= 35:
        level = "high"
    elif score >= 15:
        level = "medium"
    else:
        level = "low"
    return round(score, 1), level
