"""Patterns added from real contract clauses (review fixes 4, Part 4)."""
import unittest

from app.services.ai.liability import analyze_liability


class RealClausePatternTests(unittest.TestCase):
    def test_in_no_event_is_liable_for_adjective_damages(self):
        text = ("In no event is Sublandlord liable to Subtenant for consequential, "
                "special or punitive damages, including lost profits.")
        facts = analyze_liability(text)
        self.assertEqual(facts.verdict, "capped")
        self.assertEqual(facts.cap_basis, "excluded_damages_only")

    def test_under_no_circumstances_liable_for_adjective_damages(self):
        text = ("Under no circumstances shall either party be liable for any special, "
                "indirect or consequential damages arising out of this agreement.")
        facts = analyze_liability(text)
        self.assertEqual(facts.verdict, "capped")
        self.assertEqual(facts.cap_basis, "excluded_damages_only")

    def test_not_in_the_aggregate_exceed_the_fees(self):
        text = ("The entire liability will not in the aggregate exceed the fees paid "
                "in the twelve months before the claim.")
        facts = analyze_liability(text)
        self.assertEqual(facts.verdict, "capped")
        self.assertEqual(facts.cap_basis, "fees_paid_period")

    def test_plain_liability_mention_stays_unclear(self):
        text = ("Each party will maintain general liability insurance with limits "
                "appropriate to its business.")
        self.assertEqual(analyze_liability(text).verdict, "unclear")


if __name__ == "__main__":
    unittest.main()
