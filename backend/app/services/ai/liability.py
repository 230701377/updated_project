"""Structured liability analysis: capped versus uncapped.

The risk rules can tell that a clause contains "unlimited liability" or "shall
not exceed". They cannot say *what* the cap is, whether it covers the whole
agreement or one claim type, which exceptions lift it, or whether the two
readings contradict. A reviewer needs those facts, not a keyword hit.

This module reads one clause and returns a structured record:

* verdict - ``capped``, ``capped_with_carve_outs``, ``uncapped``,
  ``conflicting`` or ``unclear``;
* cap basis - fixed amount, fees paid in a period, percentage, or only an
  exclusion of consequential damages;
* amounts - every parsed figure with its currency or percentage unit;
* carve-outs and exceptions - quoted, with character offsets into the clause;
* evidence - the sentence each fact came from, with offsets, so a human can
  verify the finding in one click;
* severity suggestion and a mitigation sentence.

It is deterministic. Nothing here is trained, and nothing changes a stored
finding unless ``FEATURE_LIABILITY_ANALYZER=1``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from app.services.ai.risk_signals import has_liability_cap, is_mutual

# Sentence boundaries: end punctuation (or a newline) followed by whitespace.
# A dot inside a section number ("Section 8.2"), a decimal or a currency
# amount is not a boundary. Common abbreviations are merged back below.
_BOUNDARY = re.compile(r"(?<=[.!?])[\"')\]]*\s+|\n\s*\n")
_ABBREV_END = re.compile(
    r"(?:\b(?:e\.g|i\.e|u\.s|u\.k|no|sec|art|inc|ltd|llc|co|corp|vs|etc|"
    r"mr|mrs|ms|dr|st)\.|(?:\b[A-Z]\.))$",
    re.I,
)

# Cap language. Each entry is one common way a clause limits liability:
# direct "shall not exceed", "in no event ... exceed", aggregate-liability
# ceilings, "limited to", "capped at", "in an amount greater than", and the
# fee/amount formula.
_CAP_PATTERNS: Tuple[re.Pattern, ...] = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        r"\bshall\s+(?:in\s+no\s+event\s+)?not\s+exceed\b",
        r"\b(?:will|would|does|do|may|can)\s+not\s+exceed\b",
        r"\bin\s+no\s+event\b[^.]{0,320}\bexceed\b",
        r"\b(?:shall|will|may|can)\s+not\s+be\s+liable\b[^.]{0,240}"
        r"\b(?:in\s+an\s+amount\s+greater\s+than|in\s+excess\s+of|beyond)\b",
        r"\b(?:shall|will)\s+be\s+liable\b[^.]{0,120}\bin\s+an\s+amount\s+greater\s+than\b",
        r"\b(?:maximum|total|aggregate|cumulative)\b[^.]{0,30}?\bliability\b"
        r"[^.]{0,300}?\b(?:limited\s+to|not\s+exceed|not\s+to\s+exceed|capped\b|"
        r"shall\s+be\s+limited|is\s+limited|will\s+be\s+limited)\b",
        r"\bliability\b[^.]{0,220}\b(?:shall\s+be|will\s+be|is|are)\s+"
        r"(?:expressly\s+|absolutely\s+)?(?:limited\b|capped\b|not\s+exceed\b)",
        r"\b(?:is|are|shall\s+be|will\s+be)\s+(?:expressly\s+)?(?:limited\s+to|capped\s+at)\b",
        r"\bexceed(?:s)?\s+(?:the\s+)?(?:total\s+)?(?:amount|sum|fees?)\b"
        r"[^.]{0,40}\b(?:actually\s+)?(?:paid|payable|received)\b",
        r"\b(?:amount|sum|fees?)\s+(?:actually\s+)?(?:paid|payable|received|pays?)\b"
        r"[^.]{0,60}\b(?:shall\s+not\s+exceed|cap(?:ped)?\b)",
        r"\bwhich\s+in\s+the\s+aggregate\s+exceed\b",
        r"\b(?:liability|damages)\b[^.]{0,80}\b(?:cap(?:ped)?\s+(?:at|of|on)|"
        r"limited\s+to|not\s+to\s+exceed)\b",
        r"\b(?:up\s+to|not\s+more\s+than)\s+(?:the\s+)?(?:total\s+)?"
        r"(?:amount|sum|fees?)\b[^.]{0,60}\b(?:paid|payable|received)\b",
        # "the entire liability ... will not in the aggregate exceed the ..."
        r"\b(?:shall|will)\s+not\s+in\s+the\s+aggregate\s+exceed\b",
    )
)

# Exclusion of consequential / indirect damages is a cap on the heads of loss
# even when no figure is written. Real contracts often spread it over a long
# sentence, so the window is generous.
_DAMAGES_WORDS = (
    r"(?:consequential|indirect|incidental|special|punitive|exemplary|"
    r"lost\s+(?:profits?|revenues?|royalt\w*|savings)|loss\s+of\s+"
    r"(?:profit|use|goodwill|revenue|data))"
)
_EXCLUSION_SENTENCE = re.compile(
    r"(?:\b(?:shall|will|may|can|does|do|is|are)\b[^.]{0,160}"
    r"\b(?:not\s+(?:be\s+)?(?:held\s+|found\s+|deemed\s+)?liable|have\s+no\s+liability|be\s+entitled\s+to\s+recover)\b"
    r"|\bneither\s+party\b[^.]{0,200}\b(?:shall|will)\b[^.]{0,100}\b(?:liable|recover)\b"
    r"|\bin\s+no\s+event\b[^.]{0,260}\b(?:be\s+liable|be\s+entitled\s+to\s+recover)\b"
    r"|\bno\s+liability\b"
    r"|\b(?:waives?|exclude[sd]?|disclaim[s]?)\b)"
    r"[^.]{0,320}?" + _DAMAGES_WORDS,
    re.I,
)
# A general exclusion of liability for a class of loss ("shall not be liable
# for any of the following types of loss or damage", "shall not be liable for
# any defect ..."). It limits exposure without naming consequential damages.
_LOSS_OBJECT = (
    r"(?:loss|damage|damages|liability|claim|defect|compensation|"
    r"reimbursement|cost|expense|lost\s+profit)"
)
_LOSS_ADJECTIVES = (r"(?:(?:special|indirect|consequential|incidental|punitive|"
                    r"exemplary|direct|general|actual)[,\s]+(?:or\s+|and\s+)?)*")
_EXCLUSION_GENERAL = re.compile(
    # "shall not be liable for ... damages", including adjective lists
    r"\b(?:shall|will|may|can|is|are)\s+not\s+(?:be\s+)?(?:held\s+|found\s+|deemed\s+)?liable\b"
    r"[^.]{0,140}\bfor\s+(?:any\s+)?(?:and\s+all\s+)?(?:types?\s+of\s+)?"
    + _LOSS_ADJECTIVES + _LOSS_OBJECT + r"\b"
    # "in no event is X liable ... for ... damages" (any word order)
    r"|\bin\s+no\s+event\b[^.]{0,120}?\bliable\b[^.]{0,120}"
    r"\bfor\s+(?:any\s+)?(?:and\s+all\s+)?(?:types?\s+of\s+)?"
    + _LOSS_ADJECTIVES + _LOSS_OBJECT + r"\b"
    # "under no circumstances shall either party be liable ... for ... damages"
    r"|\bunder\s+no\s+circumstances\b[^.]{0,120}?\bliable\b[^.]{0,120}"
    r"\bfor\s+(?:any\s+)?(?:and\s+all\s+)?(?:types?\s+of\s+)?"
    + _LOSS_ADJECTIVES + _LOSS_OBJECT + r"\b",
    re.I,
)

_UNLIMITED_SENTENCE = re.compile(
    r"\b(?:unlimited|uncapped)\s+liability\b"
    r"|\bliability[^.]{0,80}\b(?:unlimited|uncapped)\b"
    r"|\bwithout\s+(?:any\s+)?limit(?:ation)?\s+of\s+liability\b"
    r"|\bno\s+(?:limitation\s+of\s+liability|liability\s+cap)\b"
    r"|\bshall\s+not\s+be\s+subject\s+to\s+any\s+(?:limitation|cap)\b"
    r"|\bnot\s+subject\s+to\s+(?:any\s+)?(?:limitation|cap)\b"
    r"|\bwaive[sd]?\s+(?:any\s+and\s+all\s+)?(?:limitations?|liability\s+caps?)\b",
    re.I,
)
# A negation only counts when it forbids the exposure itself. "Liability shall
# be unlimited and shall not be subject to any limitation" is a double
# affirmation, not a negation; an earlier guard read the second "not" and
# suppressed the finding.
_NEGATED_UNLIMITED = re.compile(
    r"\b(?:not|no|neither|never|nor|none)\b[^.]{0,40}\b(?:unlimited|uncapped)\b|"
    r"\b(?:unlimited|uncapped)\s+liability\s+(?:shall not|does not|may not|is not)\b",
    re.I,
)
_EXCEPTION_SENTENCE = re.compile(
    r"\b(?:except|excluding|other than|nothing in this (?:section|clause|agreement|article)|"
    r"shall not (?:limit|exclude|restrict|apply)|does not (?:limit|exclude|apply)|"
    r"carve[- ]?out|notwithstanding|provided that|provided, however, that)\b",
    re.I,
)
# Exception wording that actually names something lifted out of the cap.
_SPECIFIC_EXCEPTION = re.compile(
    r"\b(?:except\s+(?:for|as\s+to|as\s+regards|in\s+the\s+event\s+of|"
    r"in\s+the\s+case\s+of|under)|other\s+than|excluding|"
    r"(?:shall|will)\s+not\s+(?:limit|exclude|restrict|apply\s+to)|"
    r"does\s+not\s+(?:limit|exclude|apply\s+to)|"
    r"nothing\s+in\s+this\b[^.]{0,80}\b(?:shall|will)\s+(?:limit|exclude|restrict))\b",
    re.I,
)

# Named carve-out categories. Order matters: the first match wins for a span.
_CARVEOUT_CATEGORIES: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bfraud\b", re.I), "fraud"),
    (re.compile(r"\b(?:wilful|willful)\s+misconduct\b", re.I), "wilful misconduct"),
    (re.compile(r"\bgross\s+negligence\b", re.I), "gross negligence"),
    (re.compile(r"\b(?:death|personal\s+injur\w*|bodily\s+injur\w*)\b", re.I),
     "death or personal injury"),
    (re.compile(r"\bconfidential\w*\b", re.I), "confidentiality"),
    (re.compile(r"\bindemnif\w*|\bindemnity\b", re.I), "indemnification"),
    (re.compile(r"\bintellectual\s+property\w*|\binfring\w*", re.I), "intellectual property"),
    (re.compile(r"\bpayment\s+obligations?\b|\bfailure\s+to\s+pay\b|\bnon-?payment\b", re.I),
     "payment obligations"),
    (re.compile(r"\btaxes\b|\btax\s+obligations?\b", re.I), "taxes"),
    (re.compile(r"\bmaterial\s+breach\b|\bbreach(?:es)?\s+of\s+"
                r"(?:this\s+)?(?:agreement|contract|article|section)\b", re.I),
     "breach of agreement"),
    (re.compile(r"\bunpaid\s+fees?\b|\bfees\s+due\b", re.I), "unpaid fees"),
    (re.compile(r"\bmisappropriation\b", re.I), "misappropriation"),
)

MONEY = re.compile(
    r"(?P<currency>usd|us\$|\$|eur|€|gbp|£)\s?"
    r"(?P<amount>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s?(?P<scale>million|billion|thousand|m|bn|k)?\b",
    re.I,
)
# Word amounts such as "Fifteen Million Dollars" or "twenty million dollars".
WORD_MONEY = re.compile(
    r"\b(?P<words>(?:(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
    r"thousand|million|billion|and)\s*){1,5})"
    r"(?:u\.?s\.?\s*)?(?P<currency>dollars?|euros?|pounds?)\b",
    re.I,
)
# The trailing boundary must not require a word character after "%", so it is
# written as a lookahead instead of ``\b``.
PERCENT = re.compile(
    r"\b(?P<amount>\d{1,3}(?:\.\d+)?)\s?(?:%|percent)(?=\s|$|[.,;)])\s*",
    re.I,
)
FEES_PERIOD = re.compile(
    r"(?P<count>twelve|six|eighteen|twenty[- ]four|three|six|12|6|18|24|3)"
    r"\s*\(?\s*(?P<digits>\d{1,2})?\s*\)?\s*[- ]?months?",
    re.I,
)
FEES_BASED = re.compile(
    r"\b(?:fees?|amounts?|sums?|charges?|payments?|prices?)\b[^.]{0,80}"
    r"\b(?:actually\s+)?(?:paid|payable|received|pays?|receives?)\b",
    re.I,
)
EXCLUSION_ONLY = re.compile(
    r"\b(?:indirect|consequential|incidental|special|punitive|exemplary)\b",
    re.I,
)

_SCALE = {"thousand": 1_000, "k": 1_000, "million": 1_000_000, "m": 1_000_000,
          "billion": 1_000_000_000, "bn": 1_000_000_000}
_WORD_COUNT = {"three": 3, "six": 6, "twelve": 12, "eighteen": 18,
               "twenty four": 24, "twenty-four": 24}
_WORD_VALUE = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}

SEVERITY_BY_VERDICT = {
    "uncapped": "critical",
    "conflicting": "critical",
    "capped_with_carve_outs": "medium",
    "capped": "low",
    "unclear": "medium",
}

#: The five direction labels the paper reports.
DIRECTIONS = ("capped", "capped_with_carve_outs", "uncapped", "conflicting", "unclear")


@dataclass
class LiabilityFacts:
    verdict: str = "unclear"
    cap_basis: str = "none"
    amounts: List[Dict] = field(default_factory=list)
    fee_period_months: Optional[int] = None
    mutual: bool = False
    carve_outs: List[Dict] = field(default_factory=list)
    exceptions: List[Dict] = field(default_factory=list)
    evidence: List[Dict] = field(default_factory=list)
    severity: str = "medium"
    mitigation: str = ""
    confidence: float = 0.5

    def to_dict(self) -> Dict:
        return {
            "verdict": self.verdict,
            "cap_basis": self.cap_basis,
            "amounts": self.amounts,
            "fee_period_months": self.fee_period_months,
            "mutual": self.mutual,
            "carve_outs": self.carve_outs,
            "exceptions": self.exceptions,
            "evidence": self.evidence,
            "severity": self.severity,
            "mitigation": self.mitigation,
            "confidence": round(self.confidence, 2),
        }


def _sentence_spans(text: str) -> List[Tuple[int, int, str]]:
    pieces: List[List] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        end = match.start()
        raw = text[start:end]
        if raw.strip():
            leading = len(raw) - len(raw.lstrip())
            piece_start = start + leading
            pieces.append([piece_start, piece_start + len(raw.strip()), raw.strip()])
        start = match.end()
    raw = text[start:]
    if raw.strip():
        leading = len(raw) - len(raw.lstrip())
        piece_start = start + leading
        pieces.append([piece_start, piece_start + len(raw.strip()), raw.strip()])
    merged: List[List] = []
    for piece in pieces:
        if merged and _ABBREV_END.search(merged[-1][2]):
            merged[-1][1] = piece[1]
            merged[-1][2] = text[merged[-1][0]:piece[1]].strip()
        else:
            merged.append(piece)
    return [(start, end, piece) for start, end, piece in merged]


def _word_amount(words: str) -> Optional[float]:
    total = 0.0
    current = 0.0
    for token in words.lower().replace("-", " ").split():
        if token == "and":
            continue
        if token == "hundred":
            current = (current or 1) * 100
        elif token == "thousand":
            total += (current or 1) * 1_000
            current = 0.0
        elif token == "million":
            total += (current or 1) * 1_000_000
            current = 0.0
        elif token == "billion":
            total += (current or 1) * 1_000_000_000
            current = 0.0
        elif token in _WORD_VALUE:
            current += _WORD_VALUE[token]
        else:
            return None
    return total + current


def _amounts(text: str) -> List[Dict]:
    found: List[Dict] = []
    for match in MONEY.finditer(text):
        raw = match.group("amount").replace(",", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        scale = (match.group("scale") or "").lower()
        value *= _SCALE.get(scale, 1)
        found.append({
            "kind": "money",
            "currency": match.group("currency"),
            "value": int(value) if value.is_integer() else value,
            "raw": match.group(0).strip(),
        })
    for match in WORD_MONEY.finditer(text):
        value = _word_amount(match.group("words"))
        if not value:
            continue
        found.append({
            "kind": "money",
            "currency": match.group("currency").lower(),
            "value": int(value) if float(value).is_integer() else value,
            "raw": match.group(0).strip(),
        })
    for match in PERCENT.finditer(text):
        try:
            value = float(match.group("amount"))
        except ValueError:
            continue
        found.append({"kind": "percentage", "value": value, "raw": match.group(0).strip()})
    return found


def _fee_period(text: str) -> Optional[int]:
    match = FEES_PERIOD.search(text)
    if not match:
        return None
    token = match.group("count").lower().strip()
    if token.isdigit():
        return int(token)
    if token in _WORD_COUNT:
        return _WORD_COUNT[token]
    digits = match.group("digits")
    return int(digits) if digits and digits.isdigit() else None


def _is_cap_sentence(sentence: str) -> bool:
    return any(pattern.search(sentence) for pattern in _CAP_PATTERNS)


def _is_exclusion_sentence(sentence: str) -> bool:
    return bool(_EXCLUSION_SENTENCE.search(sentence) or _EXCLUSION_GENERAL.search(sentence))


def _carve_out_categories(sentence: str) -> List[Tuple[int, int, str]]:
    found: List[Tuple[int, int, str]] = []
    for pattern, label in _CARVEOUT_CATEGORIES:
        for match in pattern.finditer(sentence):
            found.append((match.start(), match.end(), label))
    found.sort()
    return found


def analyze_liability(text: str) -> LiabilityFacts:
    """Read one clause and return the structured liability record."""
    body = (text or "").strip()
    facts = LiabilityFacts()
    if not body:
        return facts

    facts.amounts = _amounts(body)
    facts.fee_period_months = _fee_period(body)
    facts.mutual = is_mutual(body)

    spans = _sentence_spans(body)
    cap_sentences = [span for span in spans if _is_cap_sentence(span[2])]
    exclusion_sentences = [
        span for span in spans if _is_exclusion_sentence(span[2])
    ]
    unlimited_sentences = [
        span for span in spans
        if _UNLIMITED_SENTENCE.search(span[2]) and not _NEGATED_UNLIMITED.search(span[2])
    ]
    exception_sentences = [span for span in spans if _EXCEPTION_SENTENCE.search(span[2])]

    for start, end, sentence in cap_sentences:
        facts.evidence.append({
            "label": "cap",
            "quote": sentence[:400],
            "start": start,
            "end": end,
        })
    # An exclusion of damages is cap evidence only when it is not already in
    # the cap list; keep one evidence row per sentence.
    cap_starts = {start for start, _, _ in cap_sentences}
    for start, end, sentence in exclusion_sentences:
        if start not in cap_starts:
            facts.evidence.append({
                "label": "cap",
                "quote": sentence[:400],
                "start": start,
                "end": end,
            })
    for start, end, sentence in unlimited_sentences:
        facts.evidence.append({
            "label": "unlimited",
            "quote": sentence[:400],
            "start": start,
            "end": end,
        })
    for start, end, sentence in exception_sentences:
        facts.exceptions.append({
            "quote": sentence[:300],
            "start": start,
            "end": end,
        })

    # Carve-outs are the categories that lift the cap. They live in exception
    # sentences (often the same sentence as the cap) and are named explicitly,
    # or introduced by a specific exception phrase such as "except for ...".
    cap_starts_all = cap_starts | {start for start, _, _ in exclusion_sentences}
    unique, seen = [], set()
    for start, end, sentence in exception_sentences:
        named = _carve_out_categories(sentence)
        for offset_start, offset_end, label in named:
            if label in seen:
                continue
            seen.add(label)
            unique.append({
                "category": label,
                "quote": sentence[:300],
                "start": start + offset_start,
                "end": start + offset_end,
            })
        if named:
            continue
        specific = _SPECIFIC_EXCEPTION.search(sentence)
        if not specific:
            continue
        # A specific exception counts as a carve-out when it sits in or next
        # to a cap sentence; "except as otherwise provided by law" alone does
        # not turn a cap into a carve-out.
        near_cap = any(
            abs(start - cap_start) <= 600 for cap_start in cap_starts_all
        )
        if not near_cap:
            continue
        tail = sentence[specific.start():specific.end() + 80].strip(" ,;:-")
        label = re.sub(r"\s+", " ", tail)[:80] or "named exception"
        if label in seen:
            continue
        seen.add(label)
        unique.append({
            "category": label,
            "quote": sentence[:300],
            "start": start + specific.start(),
            "end": start + min(len(sentence), specific.end() + 80),
        })
    facts.carve_outs = unique

    has_cap_sentence = bool(cap_sentences)
    has_exclusion = bool(exclusion_sentences)
    has_cap = has_liability_cap(body) or has_cap_sentence or has_exclusion
    has_unlimited = bool(unlimited_sentences)

    # Cap basis. Prefer the cap sentence text; fall back to the whole clause.
    basis_text = " ".join(sentence for _, _, sentence in cap_sentences)
    if not basis_text:
        basis_text = " ".join(sentence for _, _, sentence in exclusion_sentences)
    basis_source = basis_text or body
    if has_cap:
        if (facts.fee_period_months is not None
                and re.search(r"\bfees?\b|\bamounts?\b|\bpaid\b|\bpayable\b",
                              basis_text or body, re.I)):
            facts.cap_basis = "fees_paid_period"
        elif FEES_BASED.search(basis_text or body):
            facts.cap_basis = "fees_based"
        elif any(amount["kind"] == "percentage"
                 for amount in _amounts(basis_text or body)):
            facts.cap_basis = "percentage"
        elif any(amount["kind"] == "money"
                 for amount in _amounts(basis_source)):
            facts.cap_basis = "fixed_amount"
        elif re.search(r"\blimited\s+to\b|\bnot\s+to\s+exceed\b|\bexceed\s+the\b",
                       basis_text or body, re.I):
            # "liability is limited to the tax assessment", "limited to the
            # fees paid" with a redacted figure: the base is stated even when
            # no amount or fee period is parsed.
            facts.cap_basis = "stated_base"
        elif has_exclusion or EXCLUSION_ONLY.search(body):
            facts.cap_basis = "excluded_damages_only"
        else:
            facts.cap_basis = "stated_without_amount"

    has_quantified_cap = facts.cap_basis in {
        "fees_paid_period", "fees_based", "percentage", "fixed_amount",
        "excluded_damages_only", "stated_base",
    }
    if has_cap and has_unlimited:
        facts.verdict = "conflicting"
    elif has_cap and has_quantified_cap:
        # Capped with carve-outs and capped without carve-outs are separate
        # directions: the carve-outs decide whether the cap is clean.
        facts.verdict = "capped_with_carve_outs" if facts.carve_outs else "capped"
    elif has_cap:
        # A cap pattern with no amount and no formula cannot be read as a cap.
        facts.verdict = "unclear"
    elif has_unlimited:
        facts.verdict = "uncapped"
    else:
        facts.verdict = "unclear"

    facts.severity = SEVERITY_BY_VERDICT.get(facts.verdict, "medium")
    if facts.verdict == "capped_with_carve_outs" and len(facts.carve_outs) >= 3:
        facts.severity = "high"
    if facts.verdict == "capped" and facts.mutual and not facts.carve_outs:
        facts.confidence = 0.85
    elif facts.verdict in {"uncapped", "conflicting"} and facts.evidence:
        facts.confidence = 0.8
    elif facts.verdict in {"capped", "capped_with_carve_outs"}:
        facts.confidence = 0.75
    else:
        facts.confidence = 0.45

    facts.mitigation = _mitigation(facts)
    return facts


def _mitigation(facts: LiabilityFacts) -> str:
    if facts.verdict == "uncapped":
        return ("Insert a mutual cap tied to fees paid in the preceding twelve months, "
                "with narrow carve-outs for fraud, wilful misconduct and IP infringement.")
    if facts.verdict == "conflicting":
        return ("One clause caps liability and another removes the cap. Decide which "
                "governs, state the cap once, and make the other clause subject to it.")
    if facts.verdict == "capped_with_carve_outs":
        listed = ", ".join(carve_out["category"] for carve_out in facts.carve_outs[:4])
        return (f"Confirm the cap covers all claims; the carve-outs ({listed}) sit outside "
                "it. Check that each carve-out is intended and priced.")
    if facts.verdict == "capped":
        return ("Keep the cap and confirm it is mutual, covers affiliates and survives "
                "termination. Record the cap basis in the contract summary.")
    return ("The clause mentions liability but states neither a cap nor unlimited exposure. "
            "Ask for the liability section as a whole before deciding.")


def is_liability_clause(text: str) -> bool:
    """Cheap check that the clause is about liability at all."""
    return bool(re.search(r"\bliability\b|\bdamages\b", text or "", re.I))


def liability_direction(text: str, company_role: Optional[str] = None) -> Dict:
    """Deterministic direction record for one clause (no model, no LLM).

    Returns the direction (capped, capped_with_carve_outs, uncapped,
    conflicting, unclear), the cap basis (amount or formula), the severity and,
    when ``company_role`` is given, the side-aware severity for that role.
    """
    from app.services import company_policy

    facts = analyze_liability(text)
    record = facts.to_dict()
    record["direction"] = facts.verdict
    record["policy_key"] = (
        "P1" if facts.verdict in {"uncapped", "conflicting"}
        else "P2" if facts.verdict in {"capped", "capped_with_carve_outs"}
        else None
    )
    if company_role in company_policy.COMPANY_ROLES:
        base = facts.severity
        if facts.verdict in {"uncapped", "conflicting"}:
            severity = company_policy.liability_severity(text, company_role)
        elif facts.verdict == "capped_with_carve_outs":
            severity = "high" if len(facts.carve_outs) >= 3 else "medium"
        elif facts.verdict == "capped":
            severity = "low"
        else:
            severity = base
        record["severity_by_role"] = severity
    return record


def enrich_liability_findings(findings: List, clauses: List[Dict]) -> List:
    """Add or remove liability findings using the structured reading.

    Only called when ``FEATURE_LIABILITY_ANALYZER=1``. It never rewrites an
    existing finding's text; it adds a structured finding when the analysis
    disagrees with the keyword layer, and it drops a keyword finding that the
    structured reading proves wrong (a capped clause flagged as uncapped).
    """
    from app.services.ai.risk import RiskHit  # local import avoids a cycle

    out = list(findings)
    for clause in clauses:
        body = clause.get("body") or ""
        page = clause.get("page_number")
        if not is_liability_clause(body):
            continue
        facts = analyze_liability(body)

        if facts.verdict == "capped":
            # Remove a keyword finding that the cap contradicts.
            out = [
                finding for finding in out
                if not (finding.source_page == page
                        and finding.finding_type in {"unlimited_liability", "uncapped_damages"})
            ]
            continue

        if facts.verdict == "capped_with_carve_outs":
            already = any(
                finding.source_page == page
                and finding.finding_type == "liability_carve_outs"
                for finding in out
            )
            if already:
                continue
            from app.services import risk_playbook

            categories = ", ".join(c["category"] for c in facts.carve_outs[:4])
            evidence = facts.carve_outs[0]["quote"] if facts.carve_outs else body[:300]
            hit = RiskHit(
                finding_type="liability_carve_outs",
                severity=facts.severity,
                score_rule=3.0,
                score_nlp=0.0,
                score_llm=0.0,
                title="Liability cap has carve-outs",
                description=(
                    f"Structured reading of '{clause.get('heading') or 'clause'}': "
                    f"verdict={facts.verdict}, basis={facts.cap_basis}, "
                    f"carve-outs={len(facts.carve_outs)} ({categories}), "
                    f"mutual={facts.mutual}."
                ),
                evidence=f"cap_basis={facts.cap_basis}; carve_outs={len(facts.carve_outs)}",
                recommendation=facts.mitigation,
                source_excerpt=evidence,
                source_page=page,
                confidence=facts.confidence,
                finding_source="rule_match",
                policy_key="P2",
            )
            out.append(risk_playbook.enrich_hit(hit, clause.get("category")))
            continue

        if facts.verdict in {"uncapped", "conflicting"}:
            already = any(
                finding.source_page == page
                and finding.finding_type in {"unlimited_liability", "uncapped_damages",
                                             "liability_cap_conflict",
                                             "liability_uncapped_structured"}
                for finding in out
            )
            if already and facts.verdict == "uncapped":
                # Direction-aware reading confirms the finding: keep it, attach
                # P1 and the structured severity, and fill blocks if missing.
                from app.services import risk_playbook

                for finding in out:
                    if (finding.source_page == page
                            and finding.finding_type in {"unlimited_liability", "uncapped_damages"}):
                        finding.policy_key = finding.policy_key or "P1"
                        finding.severity = facts.severity
                        risk_playbook.ensure_blocks(finding, clause.get("category"))
                continue
            already_conflict = any(
                finding.source_page == page
                and finding.finding_type == (
                    "liability_cap_conflict" if facts.verdict == "conflicting"
                    else "liability_uncapped_structured")
                for finding in out
            )
            if already_conflict:
                continue
            evidence = facts.evidence[0]["quote"] if facts.evidence else body[:300]
            from app.services import risk_playbook

            hit = RiskHit(
                finding_type=("liability_cap_conflict" if facts.verdict == "conflicting"
                              else "liability_uncapped_structured"),
                severity=facts.severity,
                score_rule=4.0,
                score_nlp=0.0,
                score_llm=0.0,
                title=("Liability cap contradicted inside one clause"
                       if facts.verdict == "conflicting"
                       else "Liability is uncapped"),
                description=(
                    f"Structured reading of '{clause.get('heading') or 'clause'}': "
                    f"verdict={facts.verdict}, basis={facts.cap_basis}, "
                    f"carve-outs={len(facts.carve_outs)}, mutual={facts.mutual}."
                ),
                evidence=f"cap_basis={facts.cap_basis}; fee_period_months={facts.fee_period_months}",
                recommendation=facts.mitigation,
                source_excerpt=evidence,
                source_page=page,
                confidence=facts.confidence,
                finding_source="rule_match",
                policy_key="P1",
            )
            out.append(risk_playbook.enrich_hit(hit, clause.get("category")))
    return out
