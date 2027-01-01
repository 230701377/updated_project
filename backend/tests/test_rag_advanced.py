"""Tests for answer grounding and dependency-aware reranking."""
from app.services.ai.rag_advanced import ground_answer, is_enabled, rerank
from app.services.ai.legal_query import plan_question

BLOCKS = [
    {
        "clause_id": "c1",
        "category": "limitation_of_liability",
        "body": "Each party's aggregate liability shall not exceed the fees paid in "
                "the twelve months before the claim.",
        "score": 90.0,
    },
    {
        "clause_id": "c2",
        "category": "confidentiality",
        "body": "The confidentiality obligations survive termination for five years.",
        "score": 40.0,
    },
]


def test_feature_is_off_by_default(monkeypatch):
    monkeypatch.delenv("FEATURE_RAG_ADVANCED", raising=False)
    assert is_enabled() is False


def test_enabled_flag_requires_a_true_value(monkeypatch):
    monkeypatch.setenv("FEATURE_RAG_ADVANCED", "1")
    assert is_enabled() is True
    monkeypatch.setenv("FEATURE_RAG_ADVANCED", "off")
    assert is_enabled() is False


def test_grounding_flags_an_unsupported_sentence():
    answer = (
        "Liability is capped at the fees paid in the twelve months before the claim. "
        "The supplier must deliver a fleet of spacecraft to the moon base by June."
    )
    result = ground_answer(answer, BLOCKS)
    assert result["sentences"] == 2
    assert result["supported"] == 1
    assert result["support_ratio"] == 0.5
    assert result["unsupported"][0]["sentence"].startswith("The supplier must deliver")


def test_grounding_accepts_text_taken_from_the_evidence():
    answer = "Each party's aggregate liability shall not exceed the fees paid."
    result = ground_answer(answer, BLOCKS)
    assert result["support_ratio"] == 1.0
    assert result["unsupported"] == []


def test_short_connective_sentences_are_not_flagged():
    result = ground_answer("Okay. Liability is capped by fees paid in the twelve months.",
                           BLOCKS)
    assert result["supported"] == 2


def test_rerank_promotes_the_related_category():
    plan = plan_question("What is the liability cap?")
    ordered = rerank(BLOCKS, plan, {"edges": []})
    assert ordered[0]["clause_id"] == "c1"


def test_rerank_keeps_every_block():
    plan = plan_question("What is the liability cap?")
    ordered = rerank(BLOCKS, plan, {"edges": []})
    assert {block["clause_id"] for block in ordered} == {"c1", "c2"}
