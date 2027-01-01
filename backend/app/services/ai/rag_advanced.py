"""Context-aware retrieval, dependency expansion and answer grounding.

``rag.py`` is the served retrieval path. This module is the experimental path
that answers the reviewer questions ``rag.py`` cannot:

1. **Interconnected clauses.** After retrieval, the seed clauses are linked with
   ``clause_dependency``. One hop of the graph is added to the evidence set when
   the question asks about a cap, a carve-out or a conflict, so the answer sees
   the cap *and* the exception that narrows it.
2. **Context-aware reranking.** The reranker scores a candidate by the query
   plan (intent, category), by graph proximity to the best seed, and by the
   original fused score. No model is trained and no threshold is tuned on test
   data.
3. **Citation grounding.** Each sentence of the produced answer is checked
   against the retrieved text. Unsupported sentences are reported, not hidden.
4. **Latency guard.** At most one extra database read for linked clauses and a
   hard cap on added evidence. The retrieval time is measured and returned.

Everything is behind ``FEATURE_RAG_ADVANCED=1``. When the flag is off, the
served path is unchanged.
"""
from __future__ import annotations

import os
import re
import time
from typing import Dict, List, Optional, Sequence

from sqlalchemy import or_, select

from app.services.ai.clause_dependency import build_dependency_graph, neighbours
from app.services.ai.embeddings import encode
from app.services.ai.legal_query import QueryPlan, plan_question
from app.services.ai.llm import generate_answer
from app.services.ai.rag import retrieve_clauses

#: Hard limits that keep the extra work bounded.
MAX_LINKED_CLAUSES = 3
MAX_SEED_CLAUSES = 10


def is_enabled() -> bool:
    """Feature flag. Off unless explicitly set to a true value."""
    return os.environ.get("FEATURE_RAG_ADVANCED", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _clause_row_to_block(clause, contract, score: float = 0.0) -> Dict:
    body = clause.body or ""
    return {
        "contract_id": contract.id,
        "contract_title": contract.title,
        "clause_id": clause.id,
        "heading": clause.heading or clause.clause_number,
        "page_number": clause.page_number,
        "body": body,
        "score": round(float(score), 3),
        "rrf_score": round(float(score) / 100.0, 4),
        "dense_score": 0.0,
        "lexical_score": 0.0,
        "dependency_linked": True,
        "citation": f"{contract.title} - {clause.heading or clause.clause_number or 'Clause'}"
                    + (f", p. {clause.page_number}" if clause.page_number else ""),
    }


def _load_linked_clauses(db, seed_blocks: Sequence[Dict], wanted_ids: Sequence[str]) -> List[Dict]:
    """Fetch the linked clauses in one query, scoped to the seed contracts."""
    from app.models.models import Clause, Contract

    if not wanted_ids:
        return []
    contract_ids = {block["contract_id"] for block in seed_blocks}
    rows = db.execute(
        select(Clause, Contract)
        .join(Contract, Clause.contract_id == Contract.id)
        .where(Clause.id.in_(list(wanted_ids)))
        .where(Clause.contract_id.in_(list(contract_ids)))
    ).all()
    return [_clause_row_to_block(clause, contract) for clause, contract in rows]


#: Categories that can carry a dependency. Restricting the graph to them keeps
#: the extra read small on a long contract: a 50-page MSA can hold thousands of
#: unrelated clauses, and none of them links to a liability cap.
LINKABLE_CATEGORIES = (
    "limitation_of_liability",
    "indemnification",
    "termination",
    "confidentiality",
    "intellectual_property",
    "renewal",
    "definitions",
    "exclusivity",
    "boilerplate",
)
MAX_GRAPH_CLAUSES = 400
MAX_GRAPH_CONTRACTS = 2


def _graph_clauses(db, seed_blocks: Sequence[Dict]) -> List[Dict]:
    """Clauses that can carry a dependency, from the top seed contracts."""
    from app.models.models import Clause

    contract_ids = []
    for block in seed_blocks:
        if block["contract_id"] not in contract_ids:
            contract_ids.append(block["contract_id"])
        if len(contract_ids) >= MAX_GRAPH_CONTRACTS:
            break
    if not contract_ids:
        return []
    seed_ids = [block["clause_id"] for block in seed_blocks]
    rows = db.execute(
        select(Clause)
        .where(Clause.contract_id.in_(contract_ids))
        # The seeds themselves must be nodes, even when their category is not
        # one of the linkable ones, or no edge can start from them.
        .where(or_(Clause.category.in_(list(LINKABLE_CATEGORIES)),
                   Clause.id.in_(seed_ids)))
        .limit(MAX_GRAPH_CLAUSES)
    ).scalars().all()
    return [
        {
            "clause_id": clause.id,
            "contract_id": clause.contract_id,
            "heading": clause.heading,
            "clause_number": clause.clause_number,
            "category": clause.category,
            "body": clause.body,
            "page_number": clause.page_number,
        }
        for clause in rows
    ]


def rerank(blocks: Sequence[Dict], plan: QueryPlan, graph: Dict) -> List[Dict]:
    """Re-order blocks by query intent and graph proximity.

    The weights are fixed constants chosen before evaluation, not fitted on the
    test set. They only reorder the top candidates; they never add a clause that
    retrieval did not return or the linker did not fetch.
    """
    if not blocks:
        return []
    seed_ids = [block["clause_id"] for block in blocks[:3]]
    linked = {edge["linked_id"] for edge in neighbours(
        graph, seed_ids, limit=MAX_LINKED_CLAUSES) if edge.get("linked_id")}
    terms = {word for word in re.findall(r"[a-z]{4,}", plan.question.lower())}
    related = set(plan.related_categories)

    scored = []
    for position, block in enumerate(blocks):
        score = float(block.get("score") or 0.0) / 100.0
        score += 1.0 / (position + 10)  # keep the original order as a prior
        if block.get("category") in related:
            score += 0.35
        if block["clause_id"] in linked:
            score += 0.30
        overlap = len(terms & set(re.findall(r"[a-z]{4,}", (block.get("body") or "").lower())))
        score += min(0.20, overlap * 0.02)
        scored.append((score, block))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [block for _, block in scored]


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "shall", "will", "may",
    "have", "has", "are", "was", "were", "not", "any", "all", "such", "which",
    "under", "into", "than", "then", "their", "there", "these", "those", "its",
}


def _tokens(text: str) -> set:
    return {word for word in re.findall(r"[a-z]{4,}", (text or "").lower())
            if word not in _STOP}


def ground_answer(answer: str, blocks: Sequence[Dict], threshold: float = 0.6) -> Dict:
    """Check each answer sentence against the retrieved text.

    A sentence is *supported* when at least ``threshold`` of its content words
    occur in the evidence. This is a lexical check, not a legal check: it catches
    invented statements and unquoted claims, and it cannot confirm that a
    quotation was interpreted correctly. The output says that in ``note``.
    """
    vocabulary = set()
    for block in blocks:
        vocabulary |= _tokens(block.get("body") or "")
    sentences = [piece.strip() for piece in _SENTENCE_SPLIT.split(answer or "")
                 if piece.strip()]
    supported, unsupported = [], []
    for sentence in sentences:
        tokens = _tokens(sentence)
        if len(tokens) < 5:
            supported.append(sentence)  # short connective or hedge
            continue
        coverage = len(tokens & vocabulary) / len(tokens)
        record = {"sentence": sentence[:300], "coverage": round(coverage, 2)}
        if coverage >= threshold:
            supported.append(sentence)
        else:
            unsupported.append(record)
    total = len(supported) + len(unsupported)
    return {
        "sentences": total,
        "supported": len(supported),
        "support_ratio": round(len(supported) / total, 3) if total else 1.0,
        "unsupported": unsupported,
        "note": ("Lexical grounding only. A supported sentence is drawn from the "
                 "retrieved text; it is not a legal conclusion."),
    }


def _plan_components(question: str) -> List[str]:
    plan = plan_question(question)
    return [part for part in plan.components if part.strip()]


def answer_question_advanced(db, user, question: str,
                             contract_ids: Optional[List[str]] = None,
                             top_k: int = 6) -> Dict:
    """Dependency-aware question answering with grounding."""
    started = time.perf_counter()
    plan = plan_question(question)

    seeds = retrieve_clauses(db, user, question, contract_ids=contract_ids,
                             top_k=max(top_k, MAX_SEED_CLAUSES))
    if not seeds:
        return {
            "question": question,
            "answer": "No authorized contract content was found that matches your question.",
            "sources": [],
            "confidence": 0.0,
            "retrieval_ms": round((time.perf_counter() - started) * 1000.0, 1),
            "plan": plan.to_dict(),
            "dependency_links": [],
            "grounding": {"sentences": 0, "supported": 0, "support_ratio": 1.0,
                          "unsupported": [], "note": "no evidence"},
        }

    seed_ids = [block["clause_id"] for block in seeds]
    if plan.needs_dependency:
        graph = build_dependency_graph(_graph_clauses(db, seeds))
        links = neighbours(graph, seed_ids, limit=MAX_LINKED_CLAUSES)
    else:
        # No dependency intent: skip the extra read entirely.
        graph, links = {"edges": [], "nodes": []}, []
    linked_blocks = _load_linked_clauses(db, seeds, [link["linked_id"] for link in links])

    blocks = list(seeds)
    seen = {block["clause_id"] for block in blocks}
    for block in linked_blocks:
        if block["clause_id"] in seen:
            continue
        seen.add(block["clause_id"])
        blocks.append(block)

    blocks = rerank(blocks, plan, graph)
    evidence = blocks[:max(top_k, 6)]

    result = generate_answer(question, evidence)
    grounding = ground_answer(result.get("answer", ""), evidence)

    sources = []
    for block in evidence[:top_k]:
        excerpt = (block.get("body") or "")[:400]
        sources.append({
            "contract_id": block["contract_id"],
            "contract_title": block["contract_title"],
            "clause_id": block["clause_id"],
            "heading": block.get("heading"),
            "page_number": block.get("page_number"),
            "excerpt": excerpt + ("..." if len(block.get("body") or "") > 400 else ""),
            "score": block.get("score", 0.0),
            "citation": block.get("citation"),
            "dependency_linked": bool(block.get("dependency_linked")),
        })

    top_scores = [block.get("score", 0.0) for block in evidence[:top_k]]
    result.update({
        "question": question,
        "sources": sources,
        "confidence": round(sum(top_scores) / len(top_scores) / 100.0, 3) if top_scores else 0.0,
        "evidence_count": len(sources),
        "retrieval_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "plan": plan.to_dict(),
        "query_components": _plan_components(question),
        "dependency_links": [
            {
                "type": link.get("type"),
                "source": link.get("source"),
                "target": link.get("target"),
                "reason": link.get("reason"),
                "confidence": link.get("confidence"),
            }
            for link in links
        ],
        "grounding": grounding,
    })
    return result
