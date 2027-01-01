"""Tests for the retrieval query plan."""
from app.services.ai.legal_query import content_terms, plan_question


def test_carve_out_question_needs_a_dependency():
    plan = plan_question("Is our liability capped, and which carve-outs apply?")
    assert plan.intent == "carve_out"
    assert plan.needs_dependency is True
    assert len(plan.components) == 2


def test_two_clause_question_is_split():
    plan = plan_question(
        "How do the termination and governing law provisions interact?"
    )
    assert len(plan.components) == 2
    assert plan.intent == "termination"


def test_cap_question_asks_for_linked_evidence():
    plan = plan_question("What is the liability cap?")
    assert plan.intent == "cap"
    assert plan.needs_dependency is True


def test_conflict_question_is_recognised():
    plan = plan_question("Which clause prevails if two provisions conflict?")
    assert plan.intent == "conflict"
    assert "limitation_of_liability" in plan.related_categories


def test_statement_is_not_split():
    plan = plan_question("Payment terms and renewal")
    assert plan.components == ["Payment terms and renewal"]
    assert plan.needs_dependency is False


def test_content_terms_drop_filler_and_duplicates():
    terms = content_terms("What are the termination and termination rights?")
    assert "what" not in terms
    assert terms.count("termination") == 1


def test_plan_serialises():
    plan = plan_question("Is liability capped?")
    data = plan.to_dict()
    assert data["intent"] == "cap"
    assert isinstance(data["components"], list)
