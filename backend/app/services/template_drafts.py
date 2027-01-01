"""Deterministic structured contract drafts.

Templates live in ``app/templates/contract_templates_v1.json``. This module
validates user fields, chooses a template by contract type + company role, and
renders a plain-text and DOCX draft. No ML, no LLM, no network calls.

Rules:
* Template choice is deterministic: canonical contract type -> default
  template for that type, with a fallback when a role-restricted template is
  not allowed for the given company role.
* Required fields, date order, number ranges and select options are checked
  before rendering. Unknown fields are rejected.
* Rendering is deterministic: same fields give the same text and DOCX bytes
  apart from DOCX timestamps.
"""
from __future__ import annotations

import io
import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TEMPLATES_PATH = Path(__file__).resolve().parent.parent / "templates" / "contract_templates_v1.json"

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

BUILTIN_VALUES = ("our_label", "counterparty_label", "customer_label", "provider_label")

DEFAULT_TEXT_MAX = 300
DEFAULT_TEXTAREA_MAX = 4000


class TemplateDraftError(ValueError):
    """Validation or template error with one or more human-readable messages."""

    def __init__(self, errors):
        if isinstance(errors, str):
            errors = [errors]
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


@lru_cache(maxsize=1)
def _document() -> Dict[str, Any]:
    with open(TEMPLATES_PATH, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data


def template_document() -> Dict[str, Any]:
    return _document()


def supported_contract_types() -> List[str]:
    return list(_document()["choice"].keys())


def company_roles() -> List[str]:
    return list(_document()["company_roles"])


def default_company_role() -> str:
    return _document().get("default_company_role", "supplier")


def resolve_type(raw_type: Optional[str]) -> Optional[str]:
    """Map a user-facing contract type (or alias) to a canonical type."""
    if not raw_type:
        return None
    cleaned = re.sub(r"[_\-]+", " ", str(raw_type).strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    aliases = _document()["contract_type_aliases"]
    if cleaned in aliases:
        return aliases[cleaned]
    if cleaned.replace(" ", "_") in _document()["choice"]:
        return cleaned.replace(" ", "_")
    return None


def _all_templates() -> List[Dict[str, Any]]:
    return _document()["templates"]


def get_template(template_key: str) -> Dict[str, Any]:
    for tpl in _all_templates():
        if tpl["template_key"] == template_key:
            return tpl
    raise TemplateDraftError(f"Unknown template_key '{template_key}'")


def _role_allowed(tpl: Dict[str, Any], company_role: Optional[str]) -> bool:
    roles = tpl.get("company_roles") or []
    if not roles or not company_role:
        return True
    return company_role in roles


def choose_template(contract_type: Optional[str], company_role: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Deterministic template choice by contract type and company role.

    Returns the mapped template for the canonical type when the role is allowed.
    Otherwise returns the first allowed template for that type as a fallback.
    Returns ``None`` for an unknown contract type.
    """
    canonical = resolve_type(contract_type)
    if not canonical:
        return None
    mapped_key = _document()["choice"].get(canonical)
    candidates = [t for t in _all_templates() if t["contract_type"] == canonical]
    if mapped_key:
        mapped = next((t for t in candidates if t["template_key"] == mapped_key), None)
        if mapped is not None and _role_allowed(mapped, company_role):
            return mapped
    for tpl in candidates:
        if _role_allowed(tpl, company_role):
            return tpl
    return None


def list_templates(contract_type: Optional[str] = None, company_role: Optional[str] = None) -> List[Dict[str, Any]]:
    """Public template summaries for the UI and tests."""
    canonical = resolve_type(contract_type) if contract_type else None
    templates = _all_templates()
    if contract_type:
        templates = [t for t in templates if t["contract_type"] == canonical]
    return [_public_template(t, company_role) for t in templates]


def _public_template(tpl: Dict[str, Any], company_role: Optional[str] = None) -> Dict[str, Any]:
    return {
        "template_key": tpl["template_key"],
        "name": tpl["name"],
        "document_title": tpl.get("document_title", tpl["name"]),
        "contract_type": tpl["contract_type"],
        "description": tpl.get("description", ""),
        "company_roles": tpl.get("company_roles", []),
        "allowed_for_role": _role_allowed(tpl, company_role) if company_role else True,
        "required_clauses": tpl.get("required_clauses", []),
        "recommended_clauses": tpl.get("recommended_clauses", []),
        "expected_clause_categories": tpl.get("expected_clause_categories", []),
        "fields": tpl.get("fields", []),
        "clauses": [
            {"clause_number": c.get("clause_number", ""), "heading": c["heading"]}
            for c in tpl["clauses"]
        ],
        "clause_count": len(tpl["clauses"]),
    }


def _field_schema(tpl: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {f["key"]: f for f in tpl.get("fields", [])}


def validate_fields(
    tpl: Dict[str, Any],
    fields: Optional[Dict[str, Any]],
    company_role: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Validate and clean fields for one template.

    Returns ``(cleaned_values, errors)``. ``errors`` is empty on success.
    """
    errors: List[str] = []
    schema = _field_schema(tpl)
    fields = fields or {}
    if not isinstance(fields, dict):
        return {}, ["fields must be an object"]

    role = company_role or default_company_role()
    if role not in _document()["company_roles"]:
        errors.append(
            f"company_role must be one of {list(_document()['company_roles'])}"
        )

    for key in fields:
        if key not in schema:
            errors.append(f"Unknown field '{key}'")

    cleaned: Dict[str, Any] = {}
    for key, spec in schema.items():
        raw = fields.get(key)
        empty = raw is None or (isinstance(raw, str) and raw.strip() == "")
        if empty:
            if "default" in spec and spec["default"] is not None:
                cleaned[key] = spec["default"]
            elif spec.get("required"):
                errors.append(f"'{spec.get('label', key)}' is required")
                cleaned[key] = None
            else:
                cleaned[key] = ""
            continue

        ftype = spec.get("type", "text")
        if ftype in ("text", "textarea"):
            if not isinstance(raw, str):
                errors.append(f"'{spec.get('label', key)}' must be text")
                continue
            value = raw.strip()
            if ftype == "text":
                value = re.sub(r"\s+", " ", value.replace("\r", " ").replace("\n", " "))
            else:
                value = value.replace("\r\n", "\n").replace("\r", "\n")
            if CONTROL_RE.search(value):
                errors.append(f"'{spec.get('label', key)}' contains control characters")
                continue
            max_len = int(spec.get("max_length") or (DEFAULT_TEXTAREA_MAX if ftype == "textarea" else DEFAULT_TEXT_MAX))
            if len(value) > max_len:
                errors.append(f"'{spec.get('label', key)}' is longer than {max_len} characters")
                continue
            cleaned[key] = value

        elif ftype == "date":
            if not isinstance(raw, str) or not DATE_RE.match(raw.strip()):
                errors.append(f"'{spec.get('label', key)}' must be a date in YYYY-MM-DD format")
                continue
            try:
                datetime.strptime(raw.strip(), "%Y-%m-%d")
            except ValueError:
                errors.append(f"'{spec.get('label', key)}' is not a valid date")
                continue
            cleaned[key] = raw.strip()

        elif ftype == "number":
            if isinstance(raw, bool):
                errors.append(f"'{spec.get('label', key)}' must be a number")
                continue
            try:
                if isinstance(raw, str):
                    text = raw.strip()
                    if not re.match(r"^-?\d+(\.\d+)?$", text):
                        raise ValueError
                    number = float(text)
                else:
                    number = float(raw)
            except (TypeError, ValueError):
                errors.append(f"'{spec.get('label', key)}' must be a number")
                continue
            if spec.get("integer") and not number.is_integer():
                errors.append(f"'{spec.get('label', key)}' must be a whole number")
                continue
            if "min" in spec and number < spec["min"]:
                errors.append(f"'{spec.get('label', key)}' must be at least {spec['min']}")
                continue
            if "max" in spec and number > spec["max"]:
                errors.append(f"'{spec.get('label', key)}' must be at most {spec['max']}")
                continue
            cleaned[key] = int(number) if spec.get("integer") else number

        elif ftype == "select":
            value = str(raw).strip()
            options = spec.get("options") or []
            if value not in options:
                errors.append(
                    f"'{spec.get('label', key)}' must be one of {options}"
                )
                continue
            cleaned[key] = value

        else:
            errors.append(f"Field '{key}' has unsupported type '{ftype}'")

    effective = cleaned.get("effective_date")
    expiration = cleaned.get("expiration_date")
    if isinstance(effective, str) and isinstance(expiration, str):
        if effective > expiration:
            errors.append("Expiration date must be on or after the effective date")

    return cleaned, errors


def _labels_for(tpl: Dict[str, Any], company_role: Optional[str]) -> Dict[str, str]:
    role = company_role or default_company_role()
    labels = (tpl.get("role_party_labels") or {}).get(role) or {}
    our = labels.get("our_label", "Party")
    counterparty = labels.get("counterparty_label", "Party")
    return {
        "our_label": our,
        "counterparty_label": counterparty,
        "customer_label": labels.get("customer_label") or (our if our == "Customer" else counterparty),
        "provider_label": labels.get("provider_label") or (counterparty if our == "Customer" else our),
    }


def _substitute(text: str, values: Dict[str, Any], errors: List[str]) -> str:
    def repl(match):
        key = match.group(1)
        if key not in values:
            errors.append(f"Template placeholder '{key}' has no value")
            return match.group(0)
        value = values[key]
        return "" if value is None else str(value)

    return PLACEHOLDER_RE.sub(repl, text)


def render_paragraphs(
    tpl: Dict[str, Any],
    cleaned: Dict[str, Any],
    company_role: Optional[str] = None,
) -> List[str]:
    """Render the document as an ordered list of paragraphs.

    Raises ``TemplateDraftError`` when a placeholder has no value.
    """
    values = dict(cleaned)
    values.update(_labels_for(tpl, company_role))

    errors: List[str] = []
    paragraphs: List[str] = [tpl.get("document_title", tpl["name"])]
    preamble = _substitute(tpl.get("preamble", ""), values, errors)
    if preamble:
        paragraphs.append(preamble)
    for clause in tpl["clauses"]:
        heading = f"{clause.get('clause_number', '')}. {clause['heading']}".strip()
        body = _substitute(clause["body"], values, errors)
        paragraphs.append(heading)
        paragraphs.append(body)
    if errors:
        raise TemplateDraftError(errors)
    return paragraphs


def paragraphs_to_text(paragraphs: List[str]) -> str:
    return "\n\n".join(p.strip() for p in paragraphs if p and p.strip())


def render_text(tpl: Dict[str, Any], cleaned: Dict[str, Any], company_role: Optional[str] = None) -> str:
    return paragraphs_to_text(render_paragraphs(tpl, cleaned, company_role))


def paragraphs_to_docx(paragraphs: List[str]) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    for idx, text in enumerate(paragraphs):
        cleaned = (text or "").strip()
        if not cleaned:
            continue
        para = doc.add_paragraph()
        run = para.add_run(cleaned)
        if idx == 0:
            run.bold = True
            para.alignment = 1
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def text_to_docx(text: str) -> bytes:
    """Build a DOCX from user-edited draft text (one paragraph per non-empty line)."""
    paragraphs = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return paragraphs_to_docx(paragraphs)


def render_docx(tpl: Dict[str, Any], cleaned: Dict[str, Any], company_role: Optional[str] = None) -> bytes:
    return paragraphs_to_docx(render_paragraphs(tpl, cleaned, company_role))


def template_for_request(
    template_key: Optional[str] = None,
    contract_type: Optional[str] = None,
    company_role: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve a template from an explicit key or from type + role choice."""
    if template_key:
        return get_template(template_key)
    if contract_type:
        chosen = choose_template(contract_type, company_role)
        if chosen is None:
            raise TemplateDraftError(
                f"Unsupported contract_type '{contract_type}'. "
                f"Supported types: {supported_contract_types()}"
            )
        return chosen
    raise TemplateDraftError("Provide template_key or contract_type")


def preview(
    template_key: Optional[str],
    contract_type: Optional[str],
    company_role: Optional[str],
    fields: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Validate fields and render text without touching the database."""
    role = company_role or default_company_role()
    tpl = template_for_request(template_key, contract_type, role)
    cleaned, errors = validate_fields(tpl, fields, role)
    if errors:
        raise TemplateDraftError(errors)
    paragraphs = render_paragraphs(tpl, cleaned, role)
    return {
        "template_key": tpl["template_key"],
        "template_name": tpl["name"],
        "document_title": tpl.get("document_title", tpl["name"]),
        "contract_type": tpl["contract_type"],
        "company_role": role,
        "fields_used": cleaned,
        "paragraphs": paragraphs,
        "rendered_text": paragraphs_to_text(paragraphs),
        "clause_count": len(tpl["clauses"]),
    }


def sample_fields(tpl: Dict[str, Any], role: Optional[str] = None) -> Dict[str, Any]:
    """Default/sample values for tests and quick previews. Deterministic."""
    values: Dict[str, Any] = {}
    for spec in tpl.get("fields", []):
        key = spec["key"]
        if "default" in spec:
            values[key] = spec["default"]
        elif spec["type"] == "date":
            values[key] = "2026-01-01" if key == "effective_date" else "2026-12-31"
        elif spec["type"] == "number":
            values[key] = spec.get("min", 1)
        elif spec["type"] == "select":
            values[key] = (spec.get("options") or ["USD"])[0]
        elif key in ("our_company_name", "counterparty_name"):
            values[key] = "Acme Demo Ltd" if key == "our_company_name" else "Northstar Demo Inc"
        else:
            values[key] = "Sample value for " + spec.get("label", key).lower()
    return values


def ensure_template_rows(db) -> Dict[str, Any]:
    """Create or update the five standard template rows in ``contract_templates``.

    Matches an existing row by ``template_key`` or by name, so the earlier
    seeded rows ("Standard NDA", "Standard MSA", "Vendor Services Agreement")
    are reused and gain the structured schema. Returns key -> ORM row.
    """
    from sqlalchemy import or_

    from app.models.models import ContractTemplate

    rows: Dict[str, Any] = {}
    for tpl in _all_templates():
        row = (
            db.query(ContractTemplate)
            .filter(
                or_(
                    ContractTemplate.template_key == tpl["template_key"],
                    ContractTemplate.name == tpl["name"],
                )
            )
            .first()
        )
        if row is None:
            row = ContractTemplate(
                name=tpl["name"],
                contract_type=tpl["contract_type"],
                body="",
                required_clauses=[],
                recommended_clauses=[],
                description="",
            )
            db.add(row)
        row.name = tpl["name"]
        row.contract_type = tpl["contract_type"]
        row.description = tpl.get("description", "")
        row.required_clauses = tpl.get("required_clauses", [])
        row.recommended_clauses = tpl.get("recommended_clauses", [])
        row.template_key = tpl["template_key"]
        row.company_roles = tpl.get("company_roles", [])
        row.fields_schema = tpl.get("fields", [])
        row.body = "\n\n".join(
            f"{c.get('clause_number', '')}. {c['heading']}\n{c['body']}"
            for c in tpl["clauses"]
        )
        rows[tpl["template_key"]] = row
    db.flush()
    return rows
