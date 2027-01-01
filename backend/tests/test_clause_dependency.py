"""Tests for the clause-dependency linker."""
from app.services.ai.clause_dependency import (
    EDGE_TYPES,
    build_dependency_graph,
    neighbours,
    node_id,
    provisions,
)


def clause(number, heading, body, category, page=1):
    return {
        "clause_id": f"c{number}",
        "clause_number": str(number),
        "heading": heading,
        "body": body,
        "category": category,
        "page_number": page,
    }


CLAUSES = [
    clause(
        1, "Limitation of Liability",
        "Either party's aggregate liability shall not exceed the fees paid in the "
        "twelve months before the claim.",
        "limitation_of_liability", 3,
    ),
    clause(
        2, "Exceptions",
        "Notwithstanding the foregoing, nothing in this section shall limit "
        "liability for fraud or wilful misconduct.",
        "limitation_of_liability", 4,
    ),
    clause(
        3, "Indemnification",
        "The Supplier shall indemnify the Customer against third-party claims.",
        "indemnification", 5,
    ),
    clause(
        4, "Termination",
        "Either party may terminate this Agreement for material breach.",
        "termination", 6,
    ),
    clause(
        5, "Confidentiality",
        "The obligations in this section shall survive termination for five years.",
        "confidentiality", 7,
    ),
    clause(
        6, "Definitions",
        '"Confidential Information" means all non-public information disclosed by a party.',
        "definitions", 1,
    ),
    clause(
        7, "Protection",
        "The Supplier shall protect Confidential Information using reasonable care.",
        "confidentiality", 8,
    ),
    clause(
        8, "Order of Precedence",
        "In the event of a conflict, this Agreement shall prevail over any statement of work.",
        "boilerplate", 9,
    ),
]


def test_graph_links_the_cap_to_its_exception():
    graph = build_dependency_graph(CLAUSES)
    pairs = {(edge["source"], edge["target"], edge["type"]) for edge in graph["edges"]}
    assert ("c1", "c2", "cap_exception") in pairs


def test_graph_links_indemnity_to_the_cap():
    graph = build_dependency_graph(CLAUSES)
    kinds = {edge["type"] for edge in graph["edges"]}
    assert "indemnity_cap" in kinds


def test_graph_links_termination_to_survival():
    graph = build_dependency_graph(CLAUSES)
    kinds = {edge["type"] for edge in graph["edges"]}
    assert "termination_survival" in kinds


def test_graph_links_defined_term_to_its_use():
    graph = build_dependency_graph(CLAUSES)
    definition_edges = [edge for edge in graph["edges"] if edge["type"] == "definition_use"]
    assert any(edge["source"] == "c6" and edge["target"] == "c7"
               for edge in definition_edges)


def test_graph_links_precedence_to_conflict_prone_clauses():
    graph = build_dependency_graph(CLAUSES)
    assert any(edge["type"] == "precedence" and edge["source"] == "c8"
               for edge in graph["edges"])


def test_neighbours_are_one_hop_and_bounded():
    graph = build_dependency_graph(CLAUSES)
    links = neighbours(graph, ["c1"], limit=2)
    assert 1 <= len(links) <= 2
    assert all("linked_id" in link for link in links)
    assert all(link["type"] in EDGE_TYPES for link in links)
    assert all(link["linked_id"] != "c1" for link in links)


def test_graph_is_empty_for_one_clause():
    graph = build_dependency_graph([CLAUSES[0]])
    assert graph["edges"] == []
    assert len(graph["nodes"]) == 1


def test_blank_clauses_are_skipped():
    graph = build_dependency_graph([{"clause_id": "x", "body": "   "}])
    assert graph["nodes"] == []


def test_provisions_read_the_cap_and_exception_flags():
    flags = provisions(CLAUSES[0])
    assert flags["cap"] is True
    assert flags["category"] == "limitation_of_liability"


def test_node_id_prefers_the_database_id():
    assert node_id({"clause_id": "abc"}, 0) == "abc"
    assert node_id({}, 4) == "c4"
