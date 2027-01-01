"""Compliance & Security AI review engine.

Only clauses and configured risk findings present in the contract are
reported. The engine does not claim regulatory compliance merely because no
finding was raised.
"""
from app.services.ai_review.report_builder import build_role_draft

ROLE = "compliance_security"


def build_draft(contract, packet, version_summary=None):
    return build_role_draft(contract, ROLE, packet, version_summary)
