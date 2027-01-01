"""Ordering and de-duplication rules for the SQL + HNSW retrieval path."""
import unittest

from app.services.ai.rag import _fingerprint, _heap_key


class HeapOrderTests(unittest.TestCase):
    def test_heap_position_orders_by_block_then_offset(self):
        self.assertLess(_heap_key("(13,4)"), _heap_key("(78,5)"))
        self.assertLess(_heap_key("(0,7)"), _heap_key("(0,12)"))
        self.assertEqual(_heap_key("(3,2)"), _heap_key("(3,2)"))

    def test_equal_scores_keep_heap_order(self):
        candidates = [
            ({"id": "b"}, 0.5, "(78,5)"),
            ({"id": "a"}, 0.5, "(13,4)"),
            ({"id": "c"}, 0.9, "(90,5)"),
        ]
        ordered = sorted(candidates, key=lambda item: _heap_key(item[2]))
        ranked = sorted(ordered, key=lambda item: item[1], reverse=True)
        self.assertEqual([item[0]["id"] for item in ranked], ["c", "a", "b"])


class FingerprintTests(unittest.TestCase):
    def test_same_opening_text_has_same_fingerprint(self):
        one = "The Parties agree that this Agreement is confidential."
        two = "the parties   agree, that this agreement is confidential!"
        self.assertEqual(_fingerprint(one), _fingerprint(two))

    def test_duplicate_is_dropped_and_distinct_text_kept(self):
        bodies = [
            "The Parties agree that this Agreement is confidential.",
            "THE PARTIES AGREE that this agreement is confidential...",
            "Payment is due within thirty days of the invoice date.",
        ]
        seen, kept = set(), []
        for body in bodies:
            fingerprint = _fingerprint(body)
            if fingerprint and fingerprint not in seen:
                seen.add(fingerprint)
                kept.append(body)
        self.assertEqual(len(kept), 2)
        self.assertEqual(kept[0], bodies[0])

    def test_empty_or_short_text_is_not_a_key(self):
        self.assertEqual(_fingerprint("   "), "")
        self.assertEqual(_fingerprint("a"), "a")


if __name__ == "__main__":
    unittest.main()
