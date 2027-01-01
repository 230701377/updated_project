"""Legal question analysis for retrieval.

The existing splitter in ``rag`` handles the common two-clause question. It does
not know *why* the two parts belong together. "Is our liability capped, and what
carve-outs apply?" is not two independent searches: the second part is a
qualifier of the first, and the useful evidence is the pair of clauses that
answer them together.

This module turns a question into a small, explicit plan:

* ``components`` - the sub-questions, in the order the user wrote them;
* ``intent`` - what kind of legal relation is asked about;
* ``needs_dependency`` - whether the answer needs a linked clause, not just a
  matching clause.

It is deterministic and pure, so it can be tested without a database. Nothing in
the request path uses it unless ``FEATURE_RAG_ADVANCED=1``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List

#: Words that carry no retrieval signal in a legal question.
_FILLER = {
    "the", "a", "an", "of", "to", "is", "are", "was", "were", "be", "been",
    "what", "how", "does", "do", "did", "this", "that", "these", "those",
    "in", "on", "for", "and", "or", "which", "who", "when", "where", "why",
    "please", "tell", "me", "about", "regarding", "say", "says", "state",
    "states", "agreement", "contract", "clause", "provision", "provisions",
    "under", "with", "by", "as", "at", "from", "any", "there", "it", "its",
}

_LEAD = re.compile(
    r"^(?:(?:how|what|where|when|which|who|why|does|do|did|is|are|can|could|"
    r"please|list|show|explain|tell\s+me|in\s+this\s+contract)\b[\s,]*)+",
    re.I,
)

_SPLIT = re.compile(r"\s+and\s+|\s*;\s*|\s+as\s+well\s+as\s+|\s+plus\s+", re.I)

#: Intent rules. Order matters: the most specific relation wins.
_INTENTS = (
    ("conflict", re.compile(
        r"\b(conflict|inconsistent|contradict|prevail|order of precedence|"
        r"which\s+one\s+(?:applies|controls)|override)\b", re.I)),
    ("carve_out", re.compile(
        r"\b(carve[- ]?outs?|exceptions?|except|excluding|other than|"
        r"notwithstanding|subject to)\b", re.I)),
    ("cap", re.compile(
        r"\b(liability\s+cap|capped|uncapped|cap\s+on\s+liability|"
        r"limitation\s+of\s+liability|aggregate\s+liability)\b", re.I)),
    ("conditional", re.compile(
        r"\b(if|unless|provided that|conditional|condition precedent|"
        r"upon\s+notice|subject\s+to)\b", re.I)),
    ("termination", re.compile(
        r"\b(terminat\w*|expir\w*|renew\w*|surviv\w*|wind[- ]?down)\b", re.I)),
    ("obligation", re.compile(
        r"\b(obligat\w*|shall|must|required to|responsible for|deliverable\w*)\b", re.I)),
)

#: Categories that a question with this intent usually needs to see together.
_RELATED = {
    "cap": ("limitation_of_liability", "indemnification"),
    "carve_out": ("limitation_of_liability", "indemnification", "confidentiality"),
    "conflict": ("limitation_of_liability", "indemnification", "termination"),
    "conditional": ("termination", "payment_terms", "deliverables"),
    "termination": ("termination", "confidentiality", "intellectual_property", "renewal"),
    "obligation": ("deliverables", "payment_terms", "service_levels"),
}


@dataclass
class QueryPlan:
    question: str
    components: List[str] = field(default_factory=list)
    intent: str = "general"
    needs_dependency: bool = False
    related_categories: List[str] = field(default_factory=list)
    is_interrogative: bool = False

    def to_dict(self) -> dict:
        return {
            "question": self.question,
            "components": list(self.components),
            "intent": self.intent,
            "needs_dependency": self.needs_dependency,
            "related_categories": list(self.related_categories),
            "is_interrogative": self.is_interrogative,
        }


def content_terms(text: str) -> List[str]:
    """Lower-case content words of a question, in order, without duplicates."""
    seen, out = set(), []
    for token in re.findall(r"[a-z0-9][a-z0-9\-']*", (text or "").lower()):
        if len(token) < 3 or token in _FILLER or token in seen:
            continue
        seen.add(token)
        out.append(token)
    return out


def _clean(piece: str) -> str:
    text = _LEAD.sub("", (piece or "").strip()).strip(" ?.,;:")
    # A trailing verb of comparison adds no retrieval signal.
    text = re.sub(r"\b(?:interact|relate|apply|compare|differ|work|combine)\b.*$",
                  "", text, flags=re.I).strip(" ?.,;:")
    return text


def _intent(text: str) -> str:
    for name, pattern in _INTENTS:
        if pattern.search(text or ""):
            return name
    return "general"


def plan_question(question: str) -> QueryPlan:
    """Build the retrieval plan for one question.

    A question with no interrogative form is not split. A question that names a
    cap, a carve-out or a conflict is marked as needing a dependency, because the
    answer lives in two linked clauses and one clause alone will look complete
    while being wrong.
    """
    text = (question or "").strip()
    plan = QueryPlan(question=text)
    interrogative = bool(re.match(
        r"^(?:how|what|where|when|which|who|why|compare|does|do|list|show|explain|"
        r"is|are|can|could)\b", text, re.I))
    plan.is_interrogative = interrogative
    plan.intent = _intent(text)

    pieces = [_clean(piece) for piece in _SPLIT.split(text)] if interrogative else []
    pieces = [piece for piece in pieces if content_terms(piece)]
    # One component is not a decomposition; keep the whole question instead so
    # the caller does not run a second identical retrieval.
    plan.components = pieces if len(pieces) > 1 else [text]

    plan.related_categories = list(_RELATED.get(plan.intent, ()))
    plan.needs_dependency = plan.intent in _RELATED and (
        len(plan.components) > 1 or plan.intent in {"cap", "carve_out", "conflict"}
    )
    return plan
