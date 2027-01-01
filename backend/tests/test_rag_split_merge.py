"""Unit tests for the opt-in split-and-merge retrieval merge logic.

No database and no DATABASE_URL are needed.
"""
import os
import unittest
from unittest.mock import patch

from app.services.ai import rag


def block(clause_id: str, score: float = 0.5) -> dict:
    return {
        "contract_id": "c1",
        "contract_title": "Contract 1",
        "clause_id": clause_id,
        "heading": clause_id,
        "page_number": 1,
        "body": f"body {clause_id}",
        "score": score,
        "rrf_score": score,
        "dense_score": score,
        "lexical_score": score,
        "citation": f"Contract 1 - {clause_id}",
    }


class MergeTests(unittest.TestCase):
    def test_balanced_merge_reserves_one_slot_per_component(self):
        whole = [block("W1"), block("W2"), block("W3"), block("W4")]
        comp_a = [block("A1"), block("A2")]
        comp_b = [block("B1"), block("B2")]
        merged = rag._merge_component_blocks(whole, [comp_a, comp_b], limit=6,
                                             mode="balanced")
        ids = [b["clause_id"] for b in merged]
        self.assertEqual(len(ids), 6)
        self.assertIn("A1", ids)
        self.assertIn("B1", ids)
        self.assertEqual(len(ids), len(set(ids)), "merge must de-duplicate")

    def test_balanced_merge_deduplicates_shared_clause(self):
        whole = [block("A1"), block("W2")]
        comp_a = [block("A1"), block("A2")]
        comp_b = [block("A1"), block("B1")]
        merged = rag._merge_component_blocks(whole, [comp_a, comp_b], limit=8,
                                             mode="balanced")
        ids = [b["clause_id"] for b in merged]
        self.assertEqual(ids.count("A1"), 1)
        self.assertIn("B1", ids)

    def test_append_keeps_whole_backbone_first(self):
        whole = [block("W1"), block("W2")]
        comp_a = [block("A1")]
        comp_b = [block("B1")]
        merged = rag._merge_component_blocks(whole, [comp_a, comp_b], limit=4,
                                             mode="append")
        self.assertEqual([b["clause_id"] for b in merged], ["W1", "W2", "A1", "B1"])

    def test_balanced_respects_limit(self):
        whole = [block(f"W{i}") for i in range(10)]
        comp_a = [block(f"A{i}") for i in range(5)]
        comp_b = [block(f"B{i}") for i in range(5)]
        merged = rag._merge_component_blocks(whole, [comp_a, comp_b], limit=4,
                                             mode="balanced")
        self.assertEqual(len(merged), 4)


class FlagTests(unittest.TestCase):
    def test_split_merge_is_off_by_default(self):
        os.environ.pop("RAG_SPLIT_MERGE", None)
        self.assertFalse(rag._split_merge_enabled())

    def test_split_merge_env_values(self):
        for value in ("1", "on", "true"):
            os.environ["RAG_SPLIT_MERGE"] = value
            self.assertTrue(rag._split_merge_enabled(), value)
        for value in ("0", "off", "false", ""):
            os.environ["RAG_SPLIT_MERGE"] = value
            self.assertFalse(rag._split_merge_enabled(), value)
        os.environ.pop("RAG_SPLIT_MERGE", None)

    def test_flag_on_uses_balanced_merge_and_cites_both_parts(self):
        question = "How do the termination and governing law provisions interact?"

        def fake_retrieve(db, user, q, contract_ids=None, top_k=5):
            if q.startswith("How do"):
                return [block("W1"), block("W2")]
            if "termination" in q:
                return [block("T1"), block("T2")]
            if "governing" in q:
                return [block("G1"), block("G2")]
            return [block("W1"), block("W2")]

        with patch.object(rag, "retrieve_clauses", side_effect=fake_retrieve), \
                patch.object(rag, "generate_answer", return_value={"answer": "x"}):
            os.environ["RAG_SPLIT_MERGE"] = "1"
            res = rag.answer_question(None, None, question, top_k=6)
            ids = [s["clause_id"] for s in res["sources"]]
            self.assertIn("T1", ids)
            self.assertIn("G1", ids)
            self.assertEqual(res["query_components"], ["termination", "governing law"])

            os.environ["RAG_SPLIT_MERGE"] = "0"
            res_off = rag.answer_question(None, None, question, top_k=6)
            ids_off = [s["clause_id"] for s in res_off["sources"]]
            self.assertEqual(ids_off[:2], ["W1", "W2"])
        os.environ.pop("RAG_SPLIT_MERGE", None)


if __name__ == "__main__":
    unittest.main()
