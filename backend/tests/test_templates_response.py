"""Regression test for GET /api/v1/templates.

The API returned HTTP 500 for the template list. TemplateOut declared
created_at as str, but the model returns a datetime, so FastAPI raised a
ResponseValidationError. This broke the template dropdown in the New Contract
dialog. The test pins created_at as a datetime and checks JSON serialization.
"""
import json
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.models import ContractTemplate
from app.api.v1.templates import TemplateOut


class TemplateResponseTests(unittest.TestCase):
    def _row(self):
        return ContractTemplate(
            id="11111111-1111-1111-1111-111111111111",
            name="NDA",
            contract_type="nda",
            body="Body",
            required_clauses=["confidentiality"],
            recommended_clauses=[],
            description="Standard NDA",
            created_at=datetime(2026, 12, 3, 13, 56, 16, tzinfo=timezone.utc),
        )

    def test_created_at_is_datetime(self):
        out = TemplateOut.model_validate(self._row())
        self.assertIsInstance(out.created_at, datetime)

    def test_serializes_to_json(self):
        out = TemplateOut.model_validate(self._row())
        payload = out.model_dump(mode="json")
        json.dumps(payload)
        self.assertEqual(payload["name"], "NDA")


if __name__ == "__main__":
    unittest.main()
