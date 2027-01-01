"""Signal 1 of the hybrid clause classifier: keyword / regex rules.

This is the deterministic, explainable half of the fusion described in the
paper (Sec. IV-A, Eq. 1).  Every rule is a regular expression matched
case-insensitively against the clause body; a category's rule score ``r(c)`` is
``min(1, matches / 2)``, where ``matches`` counts how many distinct patterns of
that category fired.  Requiring two hits for a full score keeps a single
incidental phrase ("law") from saturating a category, while still letting
strongly worded clauses reach 1.0.

The patterns are deliberately narrow: they encode phrasing that is
characteristic of a clause type, not general legal vocabulary.  They were
written before any CUAD evaluation was run, so the measured contribution of
this signal is not the result of tuning on the test split.

No imports from ``clauses.py`` live here, so both the serving module and the
evaluation scripts can import it without a cycle.
"""
from __future__ import annotations

import re
from typing import Dict, List

#: category -> characteristic patterns.  ``re.IGNORECASE`` is applied.
RULE_PATTERNS: Dict[str, List[str]] = {
    "definitions": [
        r"\bmeans\b[^.]{0,120}\.",
        r"as used in this agreement",
        r"\bshall (?:mean|have the meaning)\b",
        r"the following terms (?:shall )?have the (?:following )?meanings?",
    ],
    "term": [
        r"term of this agreement",
        r"\bcommenc(?:e|es|ing)\b[^.]{0,40}effective date",
        r"continue (?:in effect |in force )?for (?:a period of )?(?:\w+|\d+) ?(?:months?|years?)",
        r"initial term",
    ],
    "payment_terms": [
        r"shall pay[^.]{0,80}within (?:\d+|thirty|sixty|forty[- ]five) days",
        r"\bnet \d+\b",
        r"\binvoice[sd]?\b[^.]{0,60}\b(?:payable|due)\b",
        r"late (?:payment|payments)[^.]{0,60}interest",
    ],
    "termination": [
        r"\bterminate (?:this agreement|this contract)\b",
        r"\btermination for (?:cause|convenience)\b",
        r"upon (?:written )?notice of (?:termination|breach)",
        r"\bmay terminate\b[^.]{0,60}\b(?:immediately|upon)\b",
    ],
    "confidentiality": [
        r"\bconfidential information\b",
        r"\bconfidentiality\b",
        r"\bnon-?disclosure\b",
        r"proprietary information",
    ],
    "intellectual_property": [
        r"\bintellectual property\b",
        r"\b(?:owns?|ownership of|own all right,? title)\b[^.]{0,80}\b(?:deliverables?|work product|inventions?)\b",
        r"grants? (?:to )?(?:customer|licensee|company)?[^.]{0,40}\ba (?:non-?exclusive|perpetual|royalty-?free) licen[cs]e\b",
        r"work (?:made|product) for hire",
    ],
    "indemnification": [
        r"\bindemnif(?:y|ies|ication)\b",
        r"\bhold harmless\b",
        r"\bdefend\b[^.]{0,60}\bclaims?\b",
    ],
    "limitation_of_liability": [
        r"\bliability\b[^.]{0,80}\bshall not exceed\b",
        r"\bin no event shall\b[^.]{0,80}\bliab",
        r"\bconsequential damages\b",
        r"\b(?:aggregate )?liability\b[^.]{0,40}\b(?:capped|limited)\b",
    ],
    "warranty": [
        r"\bwarrants? that\b",
        r"\brepresents? and warrants?\b",
        r"\bwarrant(?:y|ies)\b[^.]{0,40}\b(?:services?|software|goods|workmanlike)\b",
    ],
    "disclaimer": [
        r"\bas is\b",
        r"disclaim(?:s|ed)?\b[^.]{0,60}warrant",
        r"\bno warrant(?:y|ies)\b of any kind",
        r"without warrant(?:y|ies) of any kind",
    ],
    "governing_law": [
        r"\bgoverned by\b",
        r"\bconstrued (?:in accordance with|under)\b[^.]{0,60}\blaws?\b",
        r"conflict of laws",
    ],
    "jurisdiction": [
        r"\bexclusive jurisdiction\b",
        r"\bvenue\b[^.]{0,60}\b(?:lies|courts?)\b",
        r"\bsubmit to the jurisdiction\b",
        r"courts? (?:located )?in\b",
    ],
    "dispute_resolution": [
        r"\barbitration\b",
        r"\bdispute[s]?\b[^.]{0,60}\bresolved\b",
        r"\bgood faith negotiations?\b",
        r"\bmediat(?:e|ion)\b",
    ],
    "force_majeure": [
        r"\bforce majeure\b",
        r"beyond (?:its|their|the) reasonable control",
        r"\bacts? of god\b",
    ],
    "assignment": [
        r"\bassign(?:ment)?\b[^.]{0,80}\bconsent\b",
        r"\bmay not (?:be )?assign\b",
        r"\bshall not assign\b",
        r"\bassign this agreement\b",
    ],
    "notices": [
        r"\ball notices\b",
        r"\bnotices?\b[^.]{0,60}\bin writing\b",
        r"\bnotice shall be (?:deemed )?(?:given|effective)\b",
    ],
    "entire_agreement": [
        r"\bentire agreement\b",
        r"\bsupersedes? all (?:prior|previous)\b",
        r"\bcomplete and exclusive statement\b",
    ],
    "amendment": [
        r"\bamend(?:ment|ed)?\b[^.]{0,80}\bin writing\b",
        r"\bno (?:modification|amendment)\b",
        r"may (?:not|only) be (?:amended|modified)\b",
    ],
    "severability": [
        r"\bseverab(?:le|ility)\b",
        r"\bif any provision\b[^.]{0,80}\b(?:invalid|unenforceable)\b",
        r"\bremaining provisions\b",
    ],
    "waiver": [
        r"\bwaiv(?:e|er)\b",
        r"\bno failure or delay\b",
        r"\bshall not (?:be deemed|operate as) a waiver\b",
    ],
    "counterparts": [
        r"\bcounterparts?\b",
        r"\belectronic signature[s]?\b",
        r"\bfacsimile\b",
    ],
    "non_compete": [
        r"\bnon-?compet(?:e|ition)\b",
        r"\bshall not (?:directly or indirectly )?(?:engage|compete)\b",
        r"\bcompetitive (?:business|product|services?)\b",
    ],
    "non_solicitation": [
        r"\bnon-?solicit(?:ation)?\b",
        r"\bsolicit\b[^.]{0,60}\bemployees?\b",
        r"\bshall not (?:hire|solicit|recruit)\b",
    ],
    "exclusivity": [
        r"\bexclusiv(?:e|ity)\b",
        r"\bsole (?:and exclusive )?(?:supplier|distributor|provider)\b",
        r"\bshall not (?:supply|sell)\b[^.]{0,60}\bcompetitors?\b",
    ],
    "data_protection": [
        r"\bpersonal data\b",
        r"\bdata protection\b",
        r"\bgdpr\b|\bccpa\b",
        r"\bdata (?:processing|subject) (?:agreement|rights)\b",
    ],
    "audit_rights": [
        r"\baudit\b",
        r"\binspect\b[^.]{0,60}\b(?:books|records|facilities)\b",
        r"\bbooks and records\b",
    ],
    "insurance": [
        r"\binsurance\b",
        r"\bcommercial general liability\b",
        r"\b(?:certificate of insurance|additional insured)\b",
    ],
    "compliance": [
        r"\bcomply with\b[^.]{0,60}\b(?:laws?|regulations?)\b",
        r"\banti-?bribery\b|\bexport control\b",
        r"\bcompliance with\b",
    ],
    "renewal": [
        r"\brenew(?:al|ed)?\b",
        r"\bsuccessive (?:term|period)s?\b",
        r"\bextension of the term\b",
    ],
    "auto_renewal": [
        r"\bautomatically renew\b",
        r"\bauto-?renew\b",
        r"\bunless (?:either party|terminated)\b[^.]{0,60}\bnotice\b",
    ],
    "service_levels": [
        r"\bservice level[s]?\b",
        r"\buptime\b|\bavailability of \d",
        r"\bservice credits?\b",
        r"\bsla\b",
    ],
    "acceptance": [
        r"\baccept(?:ance|ed)?\b[^.]{0,60}\bdeliverables?\b",
        r"\bdeemed accepted\b",
        r"\breject(?:ion)?\b[^.]{0,60}\bdeliverables?\b",
    ],
    "deliverables": [
        r"\bdeliverables?\b",
        r"\bstatement of work\b",
        r"\bschedule a\b",
    ],
    "milestones": [
        r"\bmilestones?\b",
        r"\bproject schedule\b",
        r"\bdue date[s]?\b",
    ],
    "change_control": [
        r"\bchange (?:order|request|control)\b",
        r"\bscope (?:of work )?change\b",
        r"\bwritten change\b",
    ],
    "pricing": [
        r"\bfees?\b[^.]{0,60}\bschedule\b",
        r"\bprice[sd]?\b[^.]{0,40}\b(?:increase|adjust)ment\b",
        r"\bpricing\b",
    ],
    "taxes": [
        r"\btaxes\b",
        r"\bsales,? use\b",
        r"\bvalue added tax\b|\bvat\b",
    ],
    "expenses": [
        r"\bexpenses?\b",
        r"\breimburse(?:ment|d)?\b",
        r"\bout[- ]of[- ]pocket\b",
    ],
    "signatures": [
        r"\bin witness whereof\b",
        r"\bby:\s*_+",
        r"\bduly authorized representatives?\b",
    ],
    "boilerplate": [
        r"\bheadings?\b[^.]{0,40}\bfor convenience\b",
        r"\bfurther assurances\b",
        r"\bno third[- ]party beneficiaries\b",
    ],
}

_COMPILED: Dict[str, List[re.Pattern]] = {
    category: [re.compile(pattern, re.IGNORECASE) for pattern in patterns]
    for category, patterns in RULE_PATTERNS.items()
}

#: Two distinct pattern hits are enough for a full rule score.
HITS_FOR_FULL_SCORE = 2


def rule_scores(body: str) -> Dict[str, float]:
    """Return ``r(c)`` in [0, 1] for every category with at least one rule."""
    if not body:
        return {category: 0.0 for category in _COMPILED}
    out: Dict[str, float] = {}
    for category, patterns in _COMPILED.items():
        hits = sum(1 for pattern in patterns if pattern.search(body))
        out[category] = min(1.0, hits / HITS_FOR_FULL_SCORE)
    return out


def matched_categories(body: str) -> List[str]:
    """Categories with at least one rule hit, most specific (most hits) first."""
    scores = rule_scores(body)
    ranked = [c for c, s in scores.items() if s > 0]
    ranked.sort(key=lambda c: (-scores[c], c))
    return ranked
