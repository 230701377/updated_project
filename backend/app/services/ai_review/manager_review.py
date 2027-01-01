"""Manager AI review engine.

Business ownership, scope, deliverables, SLAs, timelines, obligations and
commercial risks are evaluated by the shared role packet.
"""
from app.services.ai_review.report_builder import build_role_draft

ROLE = "manager"


def build_draft(contract, packet, version_summary=None):
    return build_role_draft(contract, ROLE, packet, version_summary)
