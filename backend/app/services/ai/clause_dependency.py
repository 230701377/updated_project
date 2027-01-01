"""Clause-dependency linking.

A liability cap is only meaningful together with its carve-outs. An indemnity is
read against the limitation of liability. A termination clause is read with the
survival and renewal clauses. Independent clause retrieval cannot know that, so
a question about the cap returns the cap and stops, even when the answer lives
in the exception two sections later.

This module builds a small, typed link graph over the clauses of one contract:

* ``cap_exception`` - a cap and a clause that creates an exception to it;
* ``indemnity_cap`` - an indemnity and the clause that limits it;
* ``termination_survival`` - termination and the clauses that survive it;
* ``definition_use`` - a defined term and a clause that uses it;
* ``precedence`` - an order-of-precedence clause and the clauses it ranks.

It does not detect conflicts; ``conflicts.py`` already does that. This module
only answers "which other clauses must be read with this one". It is pure and
deterministic, so it can be tested without a database or a model.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence

from app.services.ai.risk_signals import has_exception, has_liability_cap

#: Edge types, in the order they are added. The order is also the tie-break when
#: a caller asks for a bounded number of linked clauses.
EDGE_TYPES = (
    "cap_exception",
    "indemnity_cap",
    "termination_survival",
    "definition_use",
    "precedence",
)

_CONDITIONAL = re.compile(
    r"\b(?:if|unless|provided that|subject to|condition precedent|upon (?:written )?notice)\b",
    re.I,
)
_OBLIGATION = re.compile(r"\b(?:shall|must|is required to|agrees to|will)\b", re.I)
_PRECEDENCE = re.compile(
    r"\b(?:order of precedence|shall prevail|prevails? over|conflict(?:s)? with|"
    r"to the extent of (?:any )?(?:conflict|inconsistency)|inconsistent with)\b",
    re.I,
)
_SURVIVAL = re.compile(r"\b(?:survive|survival|shall remain in (?:full )?(?:force|effect))\b", re.I)

_QUOTED_TERM = re.compile(r"[A-Z][A-Za-z0-9 \-]{1,40}\"?\s+means\b|[\"“]([^\"”]{2,40})[\"”]")

#: Categories that a precedence clause usually ranks.
_CONFLICT_PRONE = {
    "limitation_of_liability",
    "indemnification",
    "termination",
    "exclusivity",
    "confidentiality",
}

MAX_EDGES_PER_CLAUSE = 4


def _body(clause) -> str:
    if isinstance(clause, dict):
        return clause.get("body") or ""
    return getattr(clause, "body", "") or ""


def _category(clause) -> str:
    if isinstance(clause, dict):
        return (clause.get("category") or "").strip().lower()
    return (getattr(clause, "category", None) or "").strip().lower()


def _heading(clause) -> str:
    if isinstance(clause, dict):
        return clause.get("heading") or clause.get("clause_number") or ""
    return getattr(clause, "heading", None) or getattr(clause, "clause_number", None) or ""


def node_id(clause, index: int) -> str:
    """Stable node id: the database clause id when there is one."""
    if isinstance(clause, dict):
        for key in ("clause_id", "id", "clause_number"):
            value = clause.get(key)
            if value:
                return str(value)
        return f"c{index}"
    for attr in ("id", "clause_number"):
        value = getattr(clause, attr, None)
        if value:
            return str(value)
    return f"c{index}"


def provisions(clause) -> Dict:
    """Read one clause into the flags the linker needs."""
    text = _body(clause)
    return {
        "cap": has_liability_cap(text),
        "exception": has_exception(text),
        "conditional": bool(_CONDITIONAL.search(text)),
        "obligation": bool(_OBLIGATION.search(text)),
        "precedence": bool(_PRECEDENCE.search(text)),
        "survival": bool(_SURVIVAL.search(text)),
        "category": _category(clause),
        "words": len(text.split()),
    }


def _defined_terms(clause) -> List[str]:
    """Quoted or ``X means`` terms defined in one clause."""
    if _category(clause) != "definitions" and not re.search(r"\bmeans\b", _body(clause), re.I):
        return []
    terms: List[str] = []
    text = _body(clause)
    for match in re.finditer(r"[\"“]([^\"”]{2,40})[\"”]\s+(?:means|shall mean)", text, re.I):
        terms.append(match.group(1).strip())
    for match in re.finditer(r"(?:^|[\n;.]\s*)([A-Z][A-Za-z ]{1,35})\s+means\b", text):
        terms.append(match.group(1).strip())
    out, seen = [], set()
    for term in terms:
        key = term.lower()
        if key not in seen and len(term) >= 3:
            seen.add(key)
            out.append(term)
    return out[:20]


def _edge(source: str, target: str, kind: str, reason: str, confidence: float) -> Dict:
    return {
        "source": source,
        "target": target,
        "type": kind,
        "reason": reason,
        "confidence": round(confidence, 2),
    }


def build_dependency_graph(clauses: Sequence) -> Dict:
    """Return ``{"nodes": [...], "edges": [...], "by_id": {...}}``.

    The graph is built per contract. Callers pass the clauses of one contract
    (or one contract's retrieved context); mixing contracts would create links
    that no lawyer would accept.
    """
    clauses = [clause for clause in clauses if _body(clause).strip()]
    nodes = []
    flags: Dict[str, Dict] = {}
    for index, clause in enumerate(clauses):
        identifier = node_id(clause, index)
        nodes.append({
            "id": identifier,
            "heading": _heading(clause),
            "category": _category(clause),
            "page": (clause.get("page_number") if isinstance(clause, dict)
                     else getattr(clause, "page_number", None)),
        })
        flags[identifier] = provisions(clause)

    by_id = {clause_id: clause for clause_id, clause in zip(flags.keys(), clauses)}
    order = list(flags.keys())
    edges: List[Dict] = []
    seen: set = set()

    def add(source: str, target: str, kind: str, reason: str, confidence: float) -> None:
        if source == target:
            return
        key = (source, target, kind)
        if key in seen:
            return
        if sum(1 for edge in edges if edge["source"] == source and edge["type"] == kind) >= MAX_EDGES_PER_CLAUSE:
            return
        seen.add(key)
        edges.append(_edge(source, target, kind, reason, confidence))

    # 1. A cap and the clauses that create exceptions to it.
    cap_ids = [cid for cid in order if flags[cid]["cap"]]
    exception_ids = [cid for cid in order if flags[cid]["exception"]]
    for cap_id in cap_ids:
        for exception_id in exception_ids:
            add(cap_id, exception_id, "cap_exception",
                "cap and an exception that narrows it", 0.75)

    # 2. An indemnity is read with the clause that limits it.
    cap_categories = [cid for cid in order if flags[cid]["category"] == "limitation_of_liability"]
    indemnity_ids = [cid for cid in order if flags[cid]["category"] == "indemnification"]
    for indemnity_id in indemnity_ids:
        for cap_id in cap_categories or cap_ids:
            add(indemnity_id, cap_id, "indemnity_cap",
                "indemnity and the limitation that applies to it", 0.8)

    # 3. Termination and the clauses that survive it.
    termination_ids = [cid for cid in order if flags[cid]["category"] == "termination"]
    survival_ids = [
        cid for cid in order
        if flags[cid]["category"] in {"confidentiality", "intellectual_property", "renewal"}
        or flags[cid]["survival"]
    ]
    for termination_id in termination_ids:
        for survival_id in survival_ids:
            add(termination_id, survival_id, "termination_survival",
                "termination and a clause that survives it", 0.7)

    # 4. A defined term and the clauses that use it.
    for definition_id in [cid for cid in order if flags[cid]["category"] == "definitions"]:
        for term in _defined_terms(by_id[definition_id]):
            pattern = re.compile(rf"\b{re.escape(term)}\b", re.I)
            for cid in order:
                if cid == definition_id:
                    continue
                if pattern.search(_body(by_id[cid])):
                    add(definition_id, cid, "definition_use",
                        f"defines '{term}'", 0.6)

    # 5. An order-of-precedence clause and the clauses it ranks.
    for precedence_id in [cid for cid in order if flags[cid]["precedence"]]:
        for cid in order:
            if cid == precedence_id:
                continue
            if flags[cid]["category"] in _CONFLICT_PRONE:
                add(precedence_id, cid, "precedence",
                    "order-of-precedence clause ranks this clause", 0.8)

    return {
        "nodes": nodes,
        "edges": edges,
        "by_id": by_id,
        "contracts": sorted({
            str(clause.get("contract_id")) for clause in clauses
            if isinstance(clause, dict) and clause.get("contract_id")
        }),
    }


def neighbours(graph: Dict, ids: Iterable[str], limit: int = 5,
               types: Optional[Sequence[str]] = None) -> List[Dict]:
    """One-hop links of ``ids``, strongest first, without duplicates.

    Returns the edge dictionaries with ``source``/``target`` resolved to ids, so
    the caller can fetch the linked clauses and say why each was added.
    """
    wanted = {str(value) for value in ids if value}
    allowed = set(types) if types else set(EDGE_TYPES)
    out: List[Dict] = []
    seen: set = set()
    for edge in sorted(graph.get("edges", []),
                       key=lambda item: (-item["confidence"], item["type"])):
        if edge["type"] not in allowed:
            continue
        source, target = edge["source"], edge["target"]
        if source not in wanted and target not in wanted:
            continue
        other = target if source in wanted else source
        if other in seen or other in wanted:
            continue
        seen.add(other)
        out.append({**edge, "linked_id": other})
        if len(out) >= limit:
            break
    return out
