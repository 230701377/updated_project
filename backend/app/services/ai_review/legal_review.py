"""Legal AI review engine.

Legal checks (liability, indemnity, termination, governing law, IP,
confidentiality, residual legal risk) come from the shared role packet, so
there is one source of truth for contract-check logic.
"""
from app.services.ai_review.report_builder import build_role_draft

ROLE = "legal"


def build_draft(contract, packet, version_summary=None):
    return build_role_draft(contract, ROLE, packet, version_summary)
