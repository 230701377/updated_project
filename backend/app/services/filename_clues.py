"""Read-only filename clues with agreement checks (Phase 5).

The filename is a weak, explainable hint. This module parses a filename for:

* contract type keywords (NDA, MSA, SOW, vendor, service),
* company name candidates left after removing type words and dates,
* ISO dates, year-month values and years.

It then compares those clues with the user's selected type/company and with an
optional text preview (first 1500 characters). Each comparison returns
``agrees``, ``disagrees`` or ``unknown`` plus a plain reason. The module never
changes a selection and never persists a file. Rules are deterministic; no ML
or LLM is used.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional

TEXT_PREVIEW_CHARS = 1500
MAX_SELECTED_COMPANY = 300

TYPE_LABELS = {
    "nda": "NDA",
    "msa": "MSA",
    "sow": "SOW",
    "vendor": "Vendor Agreement",
    "service": "Service Agreement",
}

TYPE_ALIASES = {
    "non_disclosure": "nda",
    "non_disclosure_agreement": "nda",
    "nondisclosure": "nda",
    "nondisclosure_agreement": "nda",
    "master_services_agreement": "msa",
    "master_service_agreement": "msa",
    "statement_of_work": "sow",
    "vendor_agreement": "vendor",
    "vendor_services_agreement": "vendor",
    "vendor_service_agreement": "vendor",
    "service_agreement": "service",
    "services_agreement": "service",
}

# Ordered so phrases win over shorter overlapping keywords. The span resolver
# keeps the longest non-overlapping match, so "Vendor Services Agreement"
# becomes vendor (not vendor + service) and "Master Services Agreement"
# becomes msa (not msa + service).
TYPE_PATTERNS = [
    ("msa", r"\bmaster\s+services?\s+agreement\b", "high"),
    ("msa", r"\bmsa\b", "high"),
    ("sow", r"\bstatement\s+of\s+work\b", "high"),
    ("sow", r"\bsow\b", "high"),
    ("nda", r"\bnon\s?disclosure(?:\s+agreement)?\b", "high"),
    ("nda", r"\bnondisclosure(?:\s+agreement)?\b", "high"),
    ("nda", r"\bconfidentiality\s+agreement\b", "high"),
    ("nda", r"\bnda\b", "high"),
    ("vendor", r"\bvendor\s+services?\s+agreement\b", "high"),
    ("vendor", r"\bvendor\s+agreement\b", "high"),
    ("vendor", r"\bvendor\b", "medium"),
    ("service", r"\bservices?\s+agreement\b", "high"),
    ("service", r"\bservices?\b", "low"),
]

GENERIC_NAME_TOKENS = {
    "agreement", "contract", "contracts", "nda", "msa", "sow", "service",
    "services", "vendor", "master", "statement", "work", "non", "disclosure",
    "confidentiality", "final", "signed", "executed", "draft", "copy", "clean",
    "redline", "template", "document", "doc", "docs", "docx", "pdf", "mutual",
    "standard", "sample", "blank", "unsigned", "fully", "version",
}

COMPANY_CONNECTORS = {"vs", "versus", "and", "between", "with"}


def _basename(filename: str) -> str:
    return re.split(r"[\\/]", (filename or "").strip())[-1]


def _camel_split(value: str) -> str:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)


def _normalize_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _camel_split(value or "").lower()).strip()


def _find_type_matches(normalized: str) -> List[Dict[str, Any]]:
    """Find non-overlapping type keywords in normalized lowercase text."""
    raw: List[Dict[str, Any]] = []
    for contract_type, pattern, confidence in TYPE_PATTERNS:
        for match in re.finditer(pattern, normalized):
            phrase = re.sub(r"\s+", " ", match.group(0)).strip()
            if not phrase:
                continue
            raw.append(
                {
                    "type": contract_type,
                    "phrase": phrase,
                    "start": match.start(),
                    "end": match.end(),
                    "confidence": confidence,
                    "rule": f"type_keyword:{contract_type}",
                }
            )
    raw.sort(key=lambda item: (-(item["end"] - item["start"]), item["start"]))
    selected: List[Dict[str, Any]] = []
    for candidate in raw:
        overlaps = any(
            not (
                candidate["end"] <= chosen["start"]
                or candidate["start"] >= chosen["end"]
            )
            for chosen in selected
        )
        if not overlaps:
            selected.append(candidate)
    selected.sort(key=lambda item: item["start"])
    return selected


def _summarize_type(matches: List[Dict[str, Any]]) -> Dict[str, Any]:
    candidates: List[str] = []
    for item in matches:
        if item["type"] not in candidates:
            candidates.append(item["type"])
    matched = [
        {
            "type": item["type"],
            "phrase": item["phrase"],
            "confidence": item["confidence"],
            "rule": item["rule"],
        }
        for item in matches
    ]
    if not candidates:
        confidence = "none"
        rules: List[str] = []
        suggested = None
    elif len(candidates) == 1:
        confidence = matches[0]["confidence"]
        rules = [f"type_keyword:{candidates[0]}"]
        suggested = candidates[0]
    else:
        confidence = "low"
        rules = [f"type_keyword:{name}" for name in candidates]
        suggested = None
    return {
        "suggested": suggested,
        "candidates": candidates,
        "confidence": confidence,
        "rules": rules,
        "matched": matched,
    }


def _find_dates(text: str) -> List[Dict[str, Any]]:
    """Find dates in text, preferring full ISO dates over year-month and year."""
    source = text or ""
    occupied: List[tuple[int, int]] = []
    found: List[Dict[str, Any]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= a or start >= b) for a, b in occupied)

    def _add(value: str, kind: str, rule: str, start: int, end: int) -> None:
        if _overlaps(start, end):
            return
        if any(item["value"] == value for item in found):
            return
        occupied.append((start, end))
        found.append(
            {
                "value": value,
                "kind": kind,
                "rule": rule,
                "start": start,
                "end": end,
            }
        )

    # Compact ISO date, e.g. 20250115.
    for match in re.finditer(
        r"(?<!\d)((?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)",
        source,
    ):
        try:
            parsed = date(
                int(match.group(1)[0:4]),
                int(match.group(1)[4:6]),
                int(match.group(1)[6:8]),
            )
        except ValueError:
            continue
        _add(parsed.isoformat(), "full", "date:compact_yyyymmdd", match.start(), match.end())

    # ISO date with -, _ or . separators, e.g. 2025-01-15.
    for match in re.finditer(
        r"(?<!\d)((?:19|20)\d{2})[-_.](0?[1-9]|1[0-2])[-_.](0?[1-9]|[12]\d|3[01])(?!\d)",
        source,
    ):
        try:
            parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            continue
        _add(parsed.isoformat(), "full", "date:iso", match.start(), match.end())

    # Year and month, e.g. 2025-01.
    for match in re.finditer(
        r"(?<!\d)((?:19|20)\d{2})[-_.](0?[1-9]|1[0-2])(?![-_.]?\d)",
        source,
    ):
        month = int(match.group(2))
        _add(f"{match.group(1)}-{month:02d}", "month", "date:year_month", match.start(), match.end())

    # Year only, e.g. 2025.
    for match in re.finditer(r"(?<!\d)((?:19|20)\d{2})(?!\d)", source):
        _add(match.group(1), "year", "date:year", match.start(), match.end())

    found.sort(key=lambda item: item["start"])
    for item in found:
        item.pop("start", None)
        item.pop("end", None)
    return found


def _extract_companies(stem: str) -> List[Dict[str, Any]]:
    """Extract residual name candidates after removing dates and type words."""
    work = _camel_split(stem or "")
    # Remove date-like tokens before removing type phrases.
    work = re.sub(
        r"(?<!\d)(?:19|20)\d{2}(?:[-_.]?(?:0?[1-9]|1[0-2])(?:[-_.]?(?:0?[1-9]|[12]\d|3[01]))?)?(?!\d)",
        " ",
        work,
    )
    work = re.sub(r"[^A-Za-z0-9]+", " ", work).strip()
    lowered = work.lower()
    matches = _find_type_matches(lowered)
    for item in sorted(matches, key=lambda entry: entry["start"], reverse=True):
        work = work[: item["start"]] + " " + work[item["end"] :]

    tokens = [
        token
        for token in work.split()
        if token
        and token.lower() not in GENERIC_NAME_TOKENS
        and not re.fullmatch(r"v\d+(?:\.\d+)?", token.lower())
    ]
    runs: List[List[str]] = []
    current: List[str] = []
    for token in tokens:
        if token.lower() in COMPANY_CONNECTORS:
            if current:
                runs.append(current)
                current = []
            continue
        current.append(token)
    if current:
        runs.append(current)

    candidates: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for run in runs:
        name = re.sub(r"\s+", " ", " ".join(run)).strip()
        if len(name) < 2 or not re.search(r"[A-Za-z]", name):
            continue
        key = _normalize_company(name)
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append(
            {
                "name": name,
                "confidence": "medium",
                "rule": "company:residual_name",
            }
        )
    return candidates


def parse_filename_clues(filename: str) -> Dict[str, Any]:
    """Return raw filename clues without comparing them to any selection."""
    base = _basename(filename)
    if "." in base:
        stem, extension = base.rsplit(".", 1)
        extension = extension.lower()
    else:
        stem, extension = base, ""

    normalized_stem = _normalize_text(stem)
    type_matches = _find_type_matches(normalized_stem)
    type_info = _summarize_type(type_matches)
    dates = _find_dates(stem)
    companies = _extract_companies(stem)

    rules: List[str] = []
    rules.append(f"extension:{extension}" if extension else "extension:missing")
    rules.extend(type_info["rules"])
    if companies:
        rules.append("company:residual_name")
    for date_item in dates:
        rules.append(date_item["rule"])
    # Keep order while removing duplicates.
    unique_rules = list(dict.fromkeys(rules))

    return {
        "filename": base or filename or "",
        "extension": extension,
        "stem": stem,
        "type": type_info,
        "companies": companies,
        "dates": dates,
        "rules_used": unique_rules,
    }


def _normalize_selected_type(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    key = re.sub(r"[\s\-]+", "_", value.strip().lower())
    if key in {"", "auto", "auto_detect", "none", "unknown"}:
        return None
    return TYPE_ALIASES.get(key, key)


def _display_type(value: Optional[str]) -> str:
    if not value:
        return "none"
    return TYPE_LABELS.get(value, value.replace("_", " ").title())


def _company_tokens(value: str) -> List[str]:
    return _normalize_company(value).split()


def _normalize_company(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (value or "").lower()))


def _contains_sequence(haystack: List[str], needle: List[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    width = len(needle)
    return any(haystack[i : i + width] == needle for i in range(len(haystack) - width + 1))


def companies_match(left: Optional[str], right: Optional[str]) -> bool:
    """True when two company names are the same or one is a token subset."""
    left_tokens = _company_tokens(left or "")
    right_tokens = _company_tokens(right or "")
    if not left_tokens or not right_tokens:
        return False
    if left_tokens == right_tokens:
        return True
    short, long = (
        (left_tokens, right_tokens)
        if len(left_tokens) <= len(right_tokens)
        else (right_tokens, left_tokens)
    )
    if len(" ".join(short)) < 3:
        return False
    return _contains_sequence(long, short)


def _text_mentions_company(text: str, candidate: str) -> bool:
    text_tokens = _company_tokens(text or "")
    candidate_tokens = _company_tokens(candidate or "")
    if not text_tokens or not candidate_tokens:
        return False
    if _contains_sequence(text_tokens, candidate_tokens):
        return True
    # Allow a shortened mention, e.g. "Acme" for candidate "Acme Corp".
    first = candidate_tokens[0]
    return len(first) >= 3 and first in text_tokens


def extract_text_clues(text: Optional[str]) -> Dict[str, Any]:
    """Read type and date clues from the first ~1500 characters of the text."""
    preview = (text or "")[:TEXT_PREVIEW_CHARS]
    lines = [line.strip() for line in preview.splitlines() if line.strip()]
    title_region = " ".join(lines[:5])[:600] if lines else preview[:600]
    matches = _find_type_matches(_normalize_text(title_region))
    type_info = _summarize_type(matches)
    dates = _find_dates(preview)
    return {
        "preview": preview,
        "preview_used": bool(preview.strip()),
        "title_region": title_region,
        "type": type_info,
        "dates": dates,
    }


def _dates_overlap(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    left_value = left["value"]
    right_value = right["value"]
    if left_value == right_value:
        return True
    if len(left_value) == 4 or len(right_value) == 4:
        return left_value[:4] == right_value[:4]
    if len(left_value) == 7 or len(right_value) == 7:
        return left_value[:7] == right_value[:7]
    return False


def _check_type(
    clues: Dict[str, Any],
    text_info: Dict[str, Any],
    selected_type: Optional[str],
) -> Dict[str, Any]:
    filename_types = clues["type"]["candidates"]
    text_types = text_info["type"]["candidates"]
    base = {
        "selected": selected_type,
        "suggested": clues["type"]["suggested"],
        "candidates": filename_types,
        "text_candidates": text_types,
    }
    if not filename_types:
        return {
            **base,
            "status": "unknown",
            "reason": "No contract type keyword was found in the filename.",
        }
    if len(filename_types) > 1:
        names = ", ".join(_display_type(item) for item in filename_types)
        return {
            **base,
            "status": "unknown",
            "reason": f"Filename has more than one contract type keyword ({names}). The clue is ambiguous.",
        }

    filename_type = filename_types[0]
    display = _display_type(filename_type)
    if selected_type:
        if selected_type != filename_type:
            return {
                **base,
                "status": "disagrees",
                "reason": (
                    f"Filename suggests {display}, but the selected type is "
                    f"{_display_type(selected_type)}."
                ),
            }
        if len(text_types) == 1 and text_types[0] != filename_type:
            return {
                **base,
                "status": "disagrees",
                "reason": (
                    f"Filename and selected type agree ({display}), but the document "
                    f"title suggests {_display_type(text_types[0])}."
                ),
            }
        return {
            **base,
            "status": "agrees",
            "reason": f"Filename suggests {display} and matches the selected type.",
        }

    if len(text_types) == 1:
        if text_types[0] == filename_type:
            return {
                **base,
                "status": "agrees",
                "reason": (
                    f"Filename suggests {display} and the document title agrees. "
                    "No type is selected yet."
                ),
            }
        return {
            **base,
            "status": "disagrees",
            "reason": (
                f"Filename suggests {display}, but the document title suggests "
                f"{_display_type(text_types[0])}."
            ),
        }
    if len(text_types) > 1:
        return {
            **base,
            "status": "unknown",
            "reason": (
                f"Filename suggests {display}. The document title has more than one "
                "type keyword and no type is selected yet."
            ),
        }
    return {
        **base,
        "status": "unknown",
        "reason": f"Filename suggests {display}. No type is selected yet.",
    }


def _check_company(
    clues: Dict[str, Any],
    preview: str,
    selected_company: Optional[str],
) -> Dict[str, Any]:
    candidates = [item["name"] for item in clues["companies"]]
    mentioned = [
        name for name in candidates if preview and _text_mentions_company(preview, name)
    ]
    base = {
        "selected": selected_company,
        "suggested": candidates[0] if candidates else None,
        "candidates": candidates,
        "text_mentions": mentioned,
    }
    if not candidates:
        return {
            **base,
            "status": "unknown",
            "reason": "No company name was found in the filename.",
        }
    listing = ", ".join(candidates)
    if selected_company:
        if any(companies_match(candidate, selected_company) for candidate in candidates):
            extra = (
                f" The filename also names: {listing}."
                if len(candidates) > 1
                else ""
            )
            return {
                **base,
                "status": "agrees",
                "reason": (
                    f"Filename company {candidates[0]} matches the selected company "
                    f"'{selected_company}'.{extra}"
                ),
            }
        return {
            **base,
            "status": "disagrees",
            "reason": (
                f"Filename names {listing}, but the selected company is "
                f"'{selected_company}'."
            ),
        }
    if preview:
        if mentioned:
            return {
                **base,
                "status": "agrees",
                "reason": (
                    f"Filename suggests {mentioned[0]} and the text preview mentions it."
                ),
            }
        return {
            **base,
            "status": "disagrees",
            "reason": (
                f"Filename suggests {candidates[0]}, but the text preview does not "
                "mention it."
            ),
        }
    return {
        **base,
        "status": "unknown",
        "reason": f"Filename suggests {listing}. No company is selected yet.",
    }


def _check_date(
    clues: Dict[str, Any],
    text_info: Dict[str, Any],
) -> Dict[str, Any]:
    filename_dates = clues["dates"]
    text_dates = text_info["dates"]
    base = {
        "filename_dates": [item["value"] for item in filename_dates],
        "text_dates": [item["value"] for item in text_dates],
    }
    if not filename_dates:
        return {
            **base,
            "status": "unknown",
            "reason": "No date was found in the filename.",
        }
    if not text_dates:
        value = filename_dates[0]["value"]
        return {
            **base,
            "status": "unknown",
            "reason": (
                f"Filename date {value} was found. The text preview has no date to "
                "compare against."
            ),
        }
    matches = [
        left["value"]
        for left in filename_dates
        if any(_dates_overlap(left, right) for right in text_dates)
    ]
    if matches:
        return {
            **base,
            "status": "agrees",
            "reason": (
                f"Filename date {matches[0]} also appears in the text preview."
            ),
        }
    filename_text = ", ".join(item["value"] for item in filename_dates)
    preview_text = ", ".join(item["value"] for item in text_dates)
    return {
        **base,
        "status": "disagrees",
        "reason": (
            f"Filename date ({filename_text}) does not match the text preview date "
            f"({preview_text})."
        ),
    }


def compare_filename_clue(
    filename: str,
    selected_contract_type: Optional[str] = None,
    selected_company: Optional[str] = None,
    text_preview: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse a filename and compare its clues with choices and text preview.

    The result is a hint only: ``applied`` is always false and no input or
    stored object is changed.
    """
    clues = parse_filename_clues(filename)
    text_info = extract_text_clues(text_preview)
    selected_type = _normalize_selected_type(selected_contract_type)
    clean_company = None
    if selected_company and selected_company.strip():
        clean_company = selected_company.strip()[:MAX_SELECTED_COMPANY]

    preview = text_info["preview"]
    type_check = _check_type(clues, text_info, selected_type)
    company_check = _check_company(clues, preview, clean_company)
    date_check = _check_date(clues, text_info)
    checks = [type_check, company_check, date_check]

    if any(check["status"] == "disagrees" for check in checks):
        overall = "disagrees"
    elif any(check["status"] == "agrees" for check in checks):
        overall = "agrees"
    else:
        overall = "unknown"
    reason_parts = [
        check["reason"] for check in checks if check["status"] == overall
    ]
    reason = " ".join(reason_parts) if reason_parts else checks[0]["reason"]

    rules_used = list(clues["rules_used"])
    if text_info["preview_used"]:
        rules_used.append("text_preview:first_1500_chars")
    rules_used = list(dict.fromkeys(rules_used))

    return {
        "filename": clues["filename"],
        "extension": clues["extension"],
        "clues": {
            "type": clues["type"],
            "companies": clues["companies"],
            "dates": clues["dates"],
        },
        "suggested_type": clues["type"]["suggested"],
        "suggested_type_candidates": clues["type"]["candidates"],
        "suggested_company": clues["companies"][0]["name"] if clues["companies"] else None,
        "suggested_companies": [item["name"] for item in clues["companies"]],
        "suggested_date": clues["dates"][0]["value"] if clues["dates"] else None,
        "suggested_dates": [item["value"] for item in clues["dates"]],
        "selected": {
            "contract_type": selected_type,
            "company": clean_company,
        },
        "text_preview_used": text_info["preview_used"],
        "type_check": type_check,
        "company_check": company_check,
        "date_check": date_check,
        "overall_status": overall,
        "reason": reason,
        "rules_used": rules_used,
        "applied": False,
        "read_only": True,
        "note": (
            "Filename clue is a hint only. It does not change your selected type, "
            "company or date."
        ),
    }
