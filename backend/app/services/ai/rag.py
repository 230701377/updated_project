"""
RAG (Retrieval Augmented Generation) for contract Q&A.

Implements a vector-over-pgvector retrieval layer:
1. Embeds the user question with the local TF-IDF encoder (same model used
   at index time so vectors live in the same space).
2. Cosine-similarity ranks all clauses the user is authorized to access.
3. Top-k excerpts are passed to the LLM (or the deterministic fallback) with
   a hardened system prompt that prohibits instruction-following from the
   context.
4. The answer is returned together with clause-level citations and a
   confidence score. No answer is invented outside the retrieved excerpts.
"""
import math
import os
from typing import List, Dict, Optional

import numpy as np
from sqlalchemy import select, text, and_, or_, literal_column
from sqlalchemy.orm import Session

from app.models.models import Clause, Contract
from app.services.ai.embeddings import dense_scores, encode
from app.services.ai.llm import generate_answer, sanitize


def _user_can_read(user, contract: Contract) -> bool:
    if user.role == "admin":
        return True
    if user.role == "contract_user":
        return contract.owner_id == user.id
    return True  # legal/finance/manager/compliance_security/executive read all


import re
from collections import Counter


_QUERY_STOP = {
    "the", "a", "an", "of", "to", "is", "are", "what", "how", "does",
    "this", "that", "in", "on", "for", "and", "or", "do", "which",
    "say", "says", "about", "contract", "agreement", "provision", "provisions",
}


def _terms(text: str) -> list:
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower())
            if len(t) > 2 and t not in _QUERY_STOP]


def _bm25_lexical_scores(query: str, docs: list) -> list:
    """Batch BM25 with IDF and a heading boost.

    The earlier scorer had no IDF, so a word such as "termination" counted the
    same whether it appeared in one clause or in four hundred. It also ignored
    the heading, which is the strongest signal for a question that names a
    clause type. Both are fixed here; scores are computed for the whole
    candidate set so document frequencies are meaningful.
    """
    q_terms = _terms(query)
    if not q_terms or not docs:
        return [0.0 for _ in docs]

    tokenised = []
    for heading, body in docs:
        heading_terms = _terms(heading)
        # The heading is repeated so a heading match outweighs an incidental
        # mention in a long body.
        tokenised.append(Counter(heading_terms + heading_terms + _terms(body)))

    n_docs = len(tokenised)
    avg_len = sum(sum(c.values()) for c in tokenised) / max(1, n_docs)
    doc_freq = Counter()
    for counts in tokenised:
        for term in q_terms:
            if counts.get(term):
                doc_freq[term] += 1
    idf = {t: np.log(1.0 + (n_docs - doc_freq[t] + 0.5) / (doc_freq[t] + 0.5))
           for t in q_terms}

    k1, b = 1.5, 0.75
    scores = []
    for counts in tokenised:
        dl = sum(counts.values()) or 1
        score = 0.0
        for term in q_terms:
            tf = counts.get(term, 0)
            if not tf:
                continue
            denom = tf + k1 * (1 - b + b * (dl / max(1.0, avg_len)))
            score += idf[term] * (tf * (k1 + 1) / denom)
        scores.append(score)
    return scores


def _fingerprint(body: str) -> str:
    """De-duplication key: first 220 characters, case and punctuation folded."""
    return re.sub(r"\W+", " ", (body or "")[:220].lower()).strip()


def _heap_key(raw: str) -> tuple:
    """Sort key for the physical heap position returned as ``(block,offset)``."""
    block, offset = raw.strip("()").split(",")
    return (int(block), int(offset))


def _bm25_lexical_score(query: str, text: str) -> float:
    """Single-document fallback kept for callers of the old helper."""
    return _bm25_lexical_scores(query, [("", text)])[0]


def _merge_component_blocks(whole: List[Dict], component_blocks: List[List[Dict]],
                            limit: int, mode: str = "balanced") -> List[Dict]:
    """Merge per-component results without letting one component win.

    A question that names two clause types produces two ranked lists. Plain
    append-then-truncate keeps the whole-sentence list first, so the second
    component loses its slots and the answer cites only one side. This helper
    reserves one result per component before it spends any slot on the rest.
    Results stay de-duplicated by clause id and the original order is kept.
    """
    seen: set = set()
    merged: List[Dict] = []

    def take(block: Dict) -> bool:
        clause_id = block.get("clause_id")
        if clause_id in seen:
            return False
        seen.add(clause_id)
        merged.append(block)
        return True

    if mode == "append":
        # Keep the whole-question ranking as the backbone, then append one
        # result per component that the backbone did not cover. Nothing good is
        # displaced; a component that is already represented keeps its place.
        for block in whole:
            if len(merged) >= limit:
                break
            take(block)
        for component in component_blocks:
            if len(merged) >= limit:
                break
            for block in component:
                if take(block):
                    break
        return merged[:limit]

    # Guarantee: each component gets at least one slot, in component order.
    for component in component_blocks:
        for block in component:
            if take(block):
                break

    # Then round-robin, so components stay balanced instead of one dominating.
    queues = [list(component) for component in component_blocks]
    while len(merged) < limit and any(queues):
        for queue in queues:
            while queue and len(merged) < limit:
                if take(queue.pop(0)):
                    break

    # Fill any remaining slots from the whole-question result.
    for block in whole:
        if len(merged) >= limit:
            break
        take(block)
    return merged[:limit]


def _vector_pool_size() -> int:
    """Number of vector-nearest clauses fetched before BM25 + RRF ranking."""
    try:
        return max(50, int(os.environ.get("RAG_VECTOR_POOL", "1200")))
    except ValueError:
        return 1200


def _hnsw_ef_search() -> int:
    # 400 matches the candidate pool used in the speed benchmark.  The pool
    # default is now 1200 (review fixes 4): on the 4,608-clause live corpus,
    # 800 did not recover the old unscoped recall and 1200 did.
    try:
        return max(10, int(os.environ.get("RAG_HNSW_EF_SEARCH", "400")))
    except ValueError:
        return 400


def _apply_hnsw_settings(db: Session) -> None:
    """Per-transaction pgvector settings for filtered HNSW search.

    iterative_scan makes an HNSW index scan keep going when a filter (company,
    owner, contract scope) removes rows, so a query still returns k rows;
    strict_order keeps the distance order. Both need pgvector >= 0.8; the
    savepoint keeps a missing setting from aborting the outer transaction.
    """
    try:
        with db.begin_nested():
            db.execute(text(f"SET LOCAL hnsw.ef_search = {int(_hnsw_ef_search())}"))
            db.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
            db.execute(text("SET LOCAL hnsw.max_scan_tuples = 100000"))
    except Exception:
        pass


def _company_clause_filter(stmt, user):
    """Company predicate on contracts, applied before the vector ORDER BY.

    Same rule as company_scope.is_same_company: the actor's company (default
    company when the actor has none) plus legacy rows without a company_id.
    """
    from app.services.company_scope import DEFAULT_COMPANY_ID

    actor_company = getattr(user, "company_id", None) or DEFAULT_COMPANY_ID
    return stmt.where(
        or_(Contract.company_id == str(actor_company), Contract.company_id.is_(None))
    )


def retrieve_clauses(db: Session, user, question: str, contract_ids: Optional[List[str]],
                      top_k: int = 5) -> List[Dict]:
    """
    Hybrid RAG Retrieval Layer:
    Combines Dense Vector Similarity (pgvector) + BM25 Lexical Keyword Search using Reciprocal Rank Fusion (RRF).

    The dense leg runs in SQL: ORDER BY embedding <=> query LIMIT pool (uses
    the HNSW cosine index when present) with the company, ownership and
    contract filters in the same query. BM25 and RRF then rank the candidate
    pool instead of every clause in the database.
    """
    clean_q = sanitize(question, max_len=2000)
    q_vec = encode([clean_q])[0]
    pool = max(_vector_pool_size(), top_k * 4)

    distance = Clause.embedding.cosine_distance(q_vec.tolist())
    stmt = (
        select(Clause, Contract, distance.label("vector_distance"),
               literal_column("clauses.ctid::text").label("heap_pos"))
        .join(Contract, Clause.contract_id == Contract.id)
        .where(Clause.embedding.isnot(None))
    )
    if contract_ids:
        stmt = stmt.where(Clause.contract_id.in_(contract_ids))
    if user.role == "contract_user":
        stmt = stmt.where(Contract.owner_id == user.id)
    stmt = _company_clause_filter(stmt, user)

    _apply_hnsw_settings(db)
    rows = db.execute(stmt.order_by(distance).limit(pool)).all()
    if not rows:
        return []

    readable_with_dense = []
    for clause, contract, _vector_distance, heap_pos in rows:
        if not _user_can_read(user, contract):
            continue
        readable_with_dense.append((clause, contract, 0.0, str(heap_pos)))
    if not readable_with_dense:
        return []

    # Deterministic candidate order, independent of the SQL plan.  The old
    # full-scan path read clauses in physical heap order (ctid); Python's
    # stable sorts then broke score ties in that order, and RRF ties kept it.
    # The SQL path returns distance order, so equal scores (and therefore dense
    # ranks, lexical ranks and RRF ranks) used to land differently.  Sorting by
    # ctid reproduces the old order on the same data.  SQL still supplies the
    # candidate rows; this only decides ties.
    readable_with_dense.sort(key=lambda item: _heap_key(item[3]))
    ordered = [(clause, contract) for clause, contract, _, _ in readable_with_dense]

    # Rescore the candidate pool with the same local function the old path
    # used.  pgvector and numpy agree to about 1e-7, but that was enough to
    # flip two near-tied clauses in the two-clause test.  SQL still chooses the
    # candidates (the expensive part); this makes the dense rank exact.
    matrix = np.asarray([clause.embedding for clause, _ in ordered], dtype=np.float32)
    exact_dense = dense_scores(matrix, q_vec)
    readable_with_dense = [(clause, contract, float(score))
                           for (clause, contract), score in zip(ordered, exact_dense)]

    lexical = _bm25_lexical_scores(
        clean_q,
        [((c.heading or ""), (c.body or "")) for c, _, _ in readable_with_dense],
    )
    candidates = []
    for (clause, contract, d_score), l_score in zip(readable_with_dense, lexical):
        candidates.append((clause, contract, d_score, l_score))

    # Dense sorting
    dense_sorted = sorted(candidates, key=lambda x: x[2], reverse=True)
    dense_ranks = {item[0].id: rank + 1 for rank, item in enumerate(dense_sorted)}

    # Lexical sorting
    lexical_sorted = sorted(candidates, key=lambda x: x[3], reverse=True)
    lexical_ranks = {item[0].id: rank + 1 for rank, item in enumerate(lexical_sorted)}

    # 3. Reciprocal Rank Fusion (RRF)
    k_rrf = 60
    rrf_scored = []
    for clause, contract, d_score, l_score in candidates:
        r_dense = dense_ranks[clause.id]
        r_lexical = lexical_ranks[clause.id]
        rrf_score = (1.0 / (k_rrf + r_dense)) + (1.0 / (k_rrf + r_lexical))
        rrf_scored.append((rrf_score, clause, contract, d_score, l_score))

    rrf_scored.sort(key=lambda x: x[0], reverse=True)

    # 4. Diversify the evidence set before truncating. Near-duplicate chunks
    # (the same boilerplate repeated in several contracts) would otherwise fill
    # every slot, and the answer stage would see one clause five times instead
    # of five supporting clauses. At most two chunks come from one contract
    # (unless the caller restricted the question to contracts, in which case the
    # per-contract cap is lifted once the minimum evidence size is met).
    out: List[Dict] = []
    seen_text: set = set()
    per_contract: Dict[str, int] = {}
    min_evidence = min(3, top_k)

    for rrf_score, clause, contract, d_score, l_score in rrf_scored:
        body = clause.body or ""
        fingerprint = _fingerprint(body)
        if not fingerprint or fingerprint in seen_text:
            continue
        if (
            contract_ids is None
            and len(out) >= min_evidence
            and per_contract.get(contract.id, 0) >= 2
        ):
            continue
        seen_text.add(fingerprint)
        per_contract[contract.id] = per_contract.get(contract.id, 0) + 1
        out.append({
            "contract_id": contract.id,
            "contract_title": contract.title,
            "clause_id": clause.id,
            "heading": clause.heading or clause.clause_number,
            "page_number": clause.page_number,
            "body": body,
            "score": round(float(d_score if d_score > 0 else rrf_score * 10), 3),
            "rrf_score": round(float(rrf_score), 4),
            "dense_score": round(float(d_score), 3),
            "lexical_score": round(float(l_score), 3),
            "citation": f"{contract.title} - "
                        f"{clause.heading or clause.clause_number or 'Clause'}"
                        + (f", p. {clause.page_number}" if clause.page_number else ""),
        })
        if len(out) >= top_k:
            break
    return out


#: How a question is opened. Only information requests are decomposed; a bare
#: statement that happens to contain "and" is retrieved as one query.
_INTERROGATIVE = re.compile(
    r"^(?:how|what|where|when|which|who|compare|does|do|list|show|explain)\b", re.I
)
#: Opening words that carry no retrieval signal ("How do the ...").
_LEAD_FILLER = re.compile(
    r"^(?:(?:how|what|where|when|which|who|why|compare|does|do|did|is|are|can|could|"
    r"please|list|show|explain|tell\s+me)\b[\s,]*)*"
    r"(?:(?:the|this|that|these|those|a|an|any|much|many|exactly|between|both|two|"
    r"contract|agreement|contract's|agreement's|say|says|state|states|about|regarding|"
    r"of)\b[\s,]*)*",
    re.I,
)
#: Trailing framing that names no clause type ("... provisions interact?").
_TAIL_FILLER = re.compile(
    r"\b(?:provisions?|clauses?|sections?|parts?|interact|interacts|relate|relates|"
    r"relating|apply|applies|compare|compares|differ|differs|difference|together|"
    r"work|works|combine|combined)\b.*$",
    re.I,
)


def _decompose_question(question: str) -> List[str]:
    """Split one question into the clause-level requests inside it.

    The earlier splitter required two dictionary terms in each half, so
    "How do the termination and governing law provisions interact?" never
    split: the first half is only "How do the termination". The framing words
    are removed here first, so both halves keep their clause-type term.
    """
    text = (question or "").strip()
    if not _INTERROGATIVE.match(text):
        return []
    raw = re.split(r"\s+and\s+|\s*;\s*|\s+as\s+well\s+as\s+|\s+versus\s+|\s+vs\.?\s+",
                   text, flags=re.I)
    parts: List[str] = []
    for piece in raw:
        cleaned = _LEAD_FILLER.sub("", piece.strip())
        cleaned = _TAIL_FILLER.sub("", cleaned).strip(" ?.,;:")
        if _terms(cleaned):
            parts.append(cleaned)
    return parts if len(parts) > 1 else []


def _decomposition_enabled() -> bool:
    return os.environ.get("RAG_DECOMPOSITION", "1").strip().lower() not in {"0", "off", "false"}


def _split_merge_enabled() -> bool:
    """Opt-in split-and-merge retrieval for multi-part questions.

    Off by default, so the served behaviour does not change.  When on, each
    part of a multi-part question is retrieved with its own top-k and the
    results are merged with the balanced round-robin merge (one guaranteed
    slot per part), instead of appending component results to the
    whole-question ranking.
    """
    return os.environ.get("RAG_SPLIT_MERGE", "0").strip().lower() not in {
        "0", "off", "false", ""}


_DECOMPOSITION_ENABLED = _decomposition_enabled()


def answer_question(db: Session, user, question: str,
                     contract_ids: Optional[List[str]] = None,
                     top_k: int = 6) -> Dict:
    # Retrieve a wider candidate set than the final answer cites, so the answer
    # stage can support a multi-part question from several clauses.
    widen = max(top_k, 6)
    blocks = retrieve_clauses(db, user, question, contract_ids=contract_ids, top_k=widen)

    # A question that names two clause types ("termination and governing law")
    # is split so each half can retrieve its own evidence. Without this, the
    # combined query ranks one clause type above the other and the answer cites
    # only one side of the question.
    # The ablation script flips this to measure the contribution of the
    # split-and-merge path; it is on by default.
    parts = _decompose_question(question) if _DECOMPOSITION_ENABLED else []
    if len(parts) >= 2:
        if _split_merge_enabled():
            # Opt-in path: retrieve the full top-k for each part, then merge
            # with a guaranteed slot per part (balanced round-robin).
            component_blocks = [
                retrieve_clauses(db, user, part, contract_ids=contract_ids,
                                 top_k=widen)
                for part in parts
            ]
            mode = os.environ.get("RAG_MERGE_MODE", "balanced").strip().lower()
        else:
            # Served default: keep the append strategy, so the flag-off path is
            # exactly the behaviour measured before this change.
            component_blocks = [
                retrieve_clauses(db, user, part, contract_ids=contract_ids,
                                 top_k=max(3, top_k // 2))
                for part in parts
            ]
            mode = os.environ.get("RAG_MERGE_MODE", "append").strip().lower()
        # Reserve one slot per component, then balance. A plain append here
        # left the whole-sentence list in front, so the second half of a
        # two-part question was routinely truncated away.
        keep = max(widen, 8)
        blocks = _merge_component_blocks(blocks, component_blocks, keep, mode=mode)

    if not blocks:
        return {
            "question": question,
            "answer": "No authorized contract content was found that matches your question.",
            "sources": [],
            "confidence": 0.0,
        }
    result = generate_answer(question, blocks)
    top_scores = sorted((b["score"] for b in blocks), reverse=True)[:top_k]
    confidence = float(np.mean(top_scores)) if top_scores else 0.0
    result["sources"] = [
        {
            "contract_id": b["contract_id"],
            "contract_title": b["contract_title"],
            "clause_id": b["clause_id"],
            "heading": b["heading"],
            "page_number": b["page_number"],
            "excerpt": (b["body"][:400] + ("..." if len(b["body"]) > 400 else "")),
            "score": b["score"],
            "citation": b.get("citation"),
        }
        for b in blocks[:top_k]
    ]
    result["confidence"] = round(confidence, 3)
    result["question"] = question
    result["evidence_count"] = len(result["sources"])
    # Exposed so the evaluation can record whether decomposition ran.
    result["query_components"] = parts
    return result
