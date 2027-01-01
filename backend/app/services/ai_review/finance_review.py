"""Finance AI review engine.

Values are only ever taken from the extracted contract record. When a value,
term or payment condition is missing the finding says so; it is never
fabricated.
"""
from app.services.ai_review.report_builder import build_role_draft

ROLE = "finance"


def build_draft(contract, packet, version_summary=None):
    return build_role_draft(contract, ROLE, packet, version_summary)
