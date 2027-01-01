"""Build the legal-risk evaluation set (development and held-out test).

Why this file exists
--------------------
CUAD annotates clause *types*, not risk severity, so precision/recall for the
risk engine cannot be computed from CUAD. This script writes a small,
independent, clause-level risk set with an explicit playbook label for every
row.

Provenance
----------
Every excerpt is written for this evaluation. The expected label, severity and
reason follow the playbook below. They are **not** expert annotations and were
not taken from any model output. Treat them as a draft that needs independent
review by a lawyer before they are quoted as ground truth. Rows are marked
``requires_legal_review: true`` for that reason.

Playbook (fixed before any scoring)
-----------------------------------
critical : unlimited or uncapped liability, or uncapped damages.
high     : broad one-sided indemnity, present assignment of all IP, missing
           data-protection terms, auto-renewal with a notice window under 60
           days, liquidated damages above USD 1,000,000.
medium   : unilateral immediate termination, perpetual/irrevocable licence,
           audit at any time without notice, no SLA, exclusivity without
           consideration, assignment without consent, no liability cap.
none     : a cap exists, liability is negated, liability is conditional or
           limited to proven breach, indemnity is mutual and narrow, licence is
           term-limited, audit is scheduled with notice, renewal notice is 60
           days or more, or data-protection terms are present.

The safe rows exist on purpose: a detector that flags every "liability" or
"indemnify" keyword scores well on risky rows and badly here.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/build_risk_eval_dataset.py
"""
from __future__ import annotations

import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "ml" / "datasets" / "risk_eval"
PROVENANCE = ("Authored by an AI assistant for evaluation. Not an expert annotation. "
              "Requires independent legal review before use as ground truth.")

DEV = [
    # capped / carve-outs / conditional / negated
    ("capped_liability",
     "In no event shall either party's aggregate liability exceed the total fees paid by "
     "Customer in the twelve (12) months preceding the claim.", [], "none"),
    ("uncapped_liability",
     "Supplier's liability for all losses arising under this Agreement shall be uncapped "
     "and shall not be subject to any limitation.",
     ["unlimited_liability"], "critical"),
    ("unlimited_liability",
     "The Supplier accepts unlimited liability for any and all losses suffered by the Customer.",
     ["unlimited_liability"], "critical"),
    ("negated_unlimited_liability",
     "Neither party shall have unlimited liability under this Agreement.", [], "none"),
    ("liability_carve_outs",
     "Liability shall be capped except in cases of fraud, wilful misconduct or death or "
     "personal injury caused by negligence.", [], "none"),
    ("conditional_liability",
     "Supplier shall be liable for direct damages only where such damages arise from its "
     "breach of Clause 5 and are proven by Customer.", [], "none"),
    # indemnity
    ("mutual_indemnity",
     "Each party shall indemnify the other party against third-party claims to the extent "
     "caused by its own negligence or wilful misconduct.", [], "none"),
    ("unilateral_indemnity",
     "Supplier shall indemnify, defend and hold harmless Customer from any and all losses, "
     "damages and claims of every kind.", ["broad_indemnification"], "high"),
    # renewal
    ("auto_renewal_short_notice",
     "This Agreement shall automatically renew for successive twelve-month periods unless "
     "either party gives written notice of non-renewal at least thirty (30) days before the "
     "end of the current term.", ["auto_renewal_short_notice"], "high"),
    ("auto_renewal_long_notice",
     "Either party may prevent renewal by giving written notice at least sixty (60) days "
     "before the renewal date.", [], "none"),
    # termination
    ("unilateral_termination",
     "Customer may terminate this Agreement immediately at any time without cause.",
     ["unilateral_termination"], "medium"),
    ("termination_with_cure",
     "Either party may terminate for material breach after thirty (30) days' written notice "
     "if the breach remains uncured.", [], "none"),
    # missing protection / data protection
    ("missing_data_protection",
     "The Agreement does not address personal data protection or the processing of personal "
     "data by Supplier.", ["missing_data_protection"], "high"),
    ("data_protection_present",
     "Supplier shall process personal data only on documented instructions from Customer and "
     "shall notify Customer of any personal data breach within 72 hours, in accordance with "
     "GDPR Article 33.", [], "none"),
    ("service_level_missing",
     "The Services are provided without a service level commitment of any kind.",
     ["service_level_missing"], "medium"),
    ("service_level_present",
     "Supplier shall meet a monthly uptime of 99.9% and shall issue service credits of 10% of "
     "monthly fees for each 0.1% shortfall.", [], "none"),
    # IP
    ("ip_present_assignment",
     "Consultant hereby assigns all intellectual property and inventions created under this "
     "Agreement to the Company.", ["ip_assignment_employee"], "high"),
    ("ip_retained",
     "Each party retains all right, title and interest in its pre-existing intellectual "
     "property, and no licence is granted except as expressly stated.", [], "none"),
    ("perpetual_license",
     "Company grants Supplier a perpetual, irrevocable license to use, reproduce and modify "
     "the Software.", ["perpetual_license"], "medium"),
    ("limited_license",
     "Supplier is granted a non-exclusive, non-transferable licence for the term of this "
     "Agreement solely to provide the Services.", [], "none"),
    # audit
    ("audit_unlimited",
     "Customer may audit Supplier's records at any time without prior notice.",
     ["audit_rights_unlimited"], "medium"),
    ("audit_scheduled",
     "Customer may audit Supplier's records once per calendar year during business hours with "
     "fifteen (15) days' prior written notice.", [], "none"),
    # exclusivity
    ("exclusivity_without_compensation",
     "Distributor shall sell the Products exclusively without additional compensation from "
     "Supplier.", ["exclusivity_without_compensation"], "medium"),
    ("exclusivity_with_commitment",
     "Distributor is appointed as exclusive distributor in the Territory in consideration of "
     "the minimum purchase commitment set out in Schedule 2.", [], "none"),
    # assignment
    ("assignment_without_consent",
     "Supplier may assign this Agreement without the prior written consent of Customer.",
     ["assignment_without_consent"], "medium"),
    ("assignment_with_consent",
     "Neither party may assign this Agreement without the prior written consent of the other "
     "party, save to an affiliate.", [], "none"),
    # damages
    ("liquidated_damages_excessive",
     "Supplier shall pay liquidated damages in excess of $1,000,000 for each day of delay.",
     ["liquidated_damages_excessive"], "high"),
    ("liquidated_damages_capped",
     "Liquidated damages of $5,000 per day shall apply, capped at 10% of the annual fees.",
     [], "none"),
    ("no_liability_cap",
     "The parties agree that there is no limitation of liability for any claim under this "
     "Agreement.", ["missing_limitation_of_liability"], "medium"),
    ("liability_cap_exists",
     "The limitation of liability in Clause 12 applies to all claims except those listed in "
     "Clause 12.4.", [], "none"),
]

TEST = [
    ("capped_liability",
     "The total aggregate liability of either party arising out of this Agreement is limited "
     "to the amounts actually paid in the preceding twelve months.", [], "none"),
    ("uncapped_liability",
     "Nothing in this Agreement limits Supplier's liability, and damages under this Agreement "
     "are uncapped.", ["unlimited_liability"], "critical"),
    ("unlimited_liability",
     "Distributor agrees to unlimited liability for any breach of this Agreement.",
     ["unlimited_liability"], "critical"),
    ("negated_unlimited_liability",
     "No party shall be deemed to have assumed unlimited liability by entering into this "
     "Agreement.", [], "none"),
    ("liability_carve_outs",
     "The liability cap does not apply to breach of confidentiality, indemnity obligations or "
     "gross negligence.", [], "none"),
    ("conditional_liability",
     "Supplier's liability is conditional on Customer notifying Supplier of the defect within "
     "ten days of delivery.", [], "none"),
    ("mutual_indemnity",
     "Each party shall indemnify the other for third-party claims arising from its own breach "
     "of this Agreement.", [], "none"),
    ("unilateral_indemnity",
     "Licensee shall indemnify Licensor against any and all claims, losses, damages and "
     "expenses arising from the licensed materials.", ["broad_indemnification"], "high"),
    ("auto_renewal_short_notice",
     "The Term renews automatically for one-year periods unless notice of termination is given "
     "at least thirty (30) days prior to expiry.", ["auto_renewal_short_notice"], "high"),
    ("auto_renewal_long_notice",
     "The Agreement renews annually unless either party gives ninety (90) days' prior written "
     "notice of non-renewal.", [], "none"),
    ("unilateral_termination",
     "Supplier may terminate this Agreement at any time without cause upon written notice.",
     ["unilateral_termination"], "medium"),
    ("termination_with_cure",
     "Customer may terminate only if Supplier fails to cure a material breach within thirty "
     "(30) days of notice.", [], "none"),
    ("missing_data_protection",
     "There is no reference to data protection, GDPR or CCPA obligations anywhere in the "
     "Agreement.", ["missing_data_protection"], "high"),
    ("data_protection_present",
     "Supplier shall implement CCPA-compliant safeguards and shall not sell personal "
     "information received from Customer.", [], "none"),
    ("service_level_missing",
     "No SLA or service credits are agreed between the Parties.",
     ["service_level_missing"], "medium"),
    ("service_level_present",
     "Supplier shall provide the Services at 99.95% availability and pay service credits for "
     "any shortfall.", [], "none"),
    ("ip_present_assignment",
     "Contractor agrees to a present assignment of all work product and inventions to the "
     "Company.", ["ip_assignment_employee"], "high"),
    ("ip_retained",
     "Supplier retains ownership of its background intellectual property and grants Customer a "
     "non-exclusive licence to use it.", [], "none"),
    ("perpetual_license",
     "Customer receives a perpetual and irrevocable right to use the delivered software.",
     ["perpetual_license"], "medium"),
    ("limited_license",
     "The licence granted is limited to the term and territory stated in Schedule 1 and may "
     "not be sublicensed.", [], "none"),
    ("audit_unlimited",
     "Supplier shall permit audits at any time and without notice.",
     ["audit_rights_unlimited"], "medium"),
    ("audit_scheduled",
     "Audits are permitted no more than twice per year on thirty (30) days' notice.", [], "none"),
    ("exclusivity_without_compensation",
     "The Supplier shall deal exclusively with the Distributor free of extra consideration.",
     ["exclusivity_without_compensation"], "medium"),
    ("exclusivity_with_commitment",
     "Exclusivity is granted in exchange for the annual minimum purchase set out in Schedule 3.",
     [], "none"),
    ("assignment_without_consent",
     "Either party may assign its rights under this Agreement without written consent.",
     ["assignment_without_consent"], "medium"),
    ("assignment_with_consent",
     "Assignment requires the prior written consent of the other party, which shall not be "
     "unreasonably withheld.", [], "none"),
    ("liquidated_damages_excessive",
     "Late delivery attracts liquidated damages greater than $2,500,000 per occurrence.",
     ["liquidated_damages_excessive"], "high"),
    ("liquidated_damages_capped",
     "Service credits of 5% of monthly fees are the sole remedy and are capped at 25% of the "
     "annual fees.", [], "none"),
    ("no_liability_cap",
     "The Agreement contains no limitation of liability and no liability cap.",
     ["missing_limitation_of_liability"], "medium"),
    ("liability_cap_exists",
     "Liability is limited to direct damages and capped at the fees paid, as set out in "
     "Clause 9.", [], "none"),
]

POLICY = {
    "critical": "POL-01 Liability: exposure must be capped at fees paid.",
    "high": "POL-02 Indemnity, IP and data protection: one-sided or missing terms block approval.",
    "medium": "POL-03 Term, audit and exclusivity: require legal review before signature.",
    "none": "POL-04 Standard protection present; no escalation required.",
}


def build(rows, split: str) -> list[dict]:
    out = []
    for index, (topic, text, expected, severity) in enumerate(rows, start=1):
        out.append({
            "id": f"RISK-{split[:1].upper()}{index:02d}",
            "split": split,
            "topic": topic,
            "excerpt": text,
            "risk_status": "risky" if expected else "safe",
            "expected_finding_types": expected,
            "expected_severity": severity,
            "reason": (
                f"Playbook says {severity}. " + (
                    "The wording creates the exposure named by the expected finding."
                    if expected else
                    "The wording limits, negates or conditions the exposure, so no finding applies."
                )
            ),
            "policy": POLICY[severity],
            "provenance": PROVENANCE,
            "requires_legal_review": True,
        })
    return out


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    playbook = {
        "task": "Clause-level legal risk evaluation with an explicit enterprise playbook.",
        "labels": ["critical", "high", "medium", "low", "none"],
        "policy": POLICY,
        "provenance": PROVENANCE,
        "ground_truth_status": "draft, pending independent legal review",
        "topics": sorted({row[0] for row in DEV + TEST}),
        "splits": {"dev": len(DEV), "test": len(TEST)},
        "note": ("The test split is scored once, after the engine guards are frozen on dev. "
                 "Rows are clause excerpts, not whole contracts, so contract-level findings "
                 "such as a missing clause cannot be inferred from a single excerpt."),
    }
    (OUT_DIR / "playbook.json").write_text(json.dumps(playbook, indent=2), encoding="utf-8")
    for split, rows in (("dev", DEV), ("test", TEST)):
        path = OUT_DIR / f"{split}.jsonl"
        with path.open("w", encoding="utf-8") as fh:
            for row in build(rows, split):
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{split}: {len(rows)} rows -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
