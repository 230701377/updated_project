"""Re-apply the contract-type classifier to contracts already in the database.

The classifier used to fold eight of its 19 classes into a broader stored type
(consulting/sla/maintenance -> service, software -> license,
supplier/procurement/purchase -> vendor, insurance -> other), and mapped
out-of-taxonomy document titles (affiliate, co-branding, marketing, franchise,
transportation) straight onto "other". Both are fixed in the code, but rows
written before the fix keep their old value until they are re-predicted.

This script re-runs prediction on each contract's latest version text and
rewrites ``contract_type`` only where the stored value is traceable to the
classifier: a form placeholder ("auto_detect"), or exactly what the old map
produced from the contract's own prediction. Any other stored type is treated as
a human decision and left alone.

Dry run by default; pass ``--apply`` to write.

Usage (from backend/):
    python scripts/reclassify_contracts.py
    python scripts/reclassify_contracts.py --apply
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.db.session import SessionLocal  # noqa: E402
from app.models.models import Contract, ContractVersion  # noqa: E402
from app.services.ai.contract_classification_service import (  # noqa: E402
    PLACEHOLDER_CONTRACT_TYPES,
    contract_classification_service,
)

#: The class -> stored type map this script replaces.
OLD_CANONICAL_BY_CLASS = {
    "consulting": "service",
    "software": "license",
    "supplier": "vendor",
    "sla": "service",
    "maintenance": "service",
    "procurement": "vendor",
    "purchase": "vendor",
    "insurance": "other",
}


def _was_classifier_assigned(contract: Contract) -> bool:
    """True when the stored type is the classifier's own output, not a choice."""
    current = str(contract.contract_type or "").strip().lower()
    if current in PLACEHOLDER_CONTRACT_TYPES:
        return True
    predicted = str(contract.predicted_contract_type or "").strip().lower()
    if not predicted:
        return False
    return current == OLD_CANONICAL_BY_CLASS.get(predicted, predicted)


def _latest_version(db, contract_id):
    return (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract_id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the new types. Without it the script only reports.",
    )
    args = parser.parse_args()

    if not contract_classification_service.is_available:
        print("Contract type model is not available; nothing to reclassify.")
        return 2

    db = SessionLocal()
    try:
        contracts = db.query(Contract).order_by(Contract.created_at.asc()).all()
        before = Counter(str(c.contract_type or "<none>") for c in contracts)
        changes: list[tuple[str, str, str, float | None]] = []
        skipped_confirmed = 0
        skipped_no_text = 0

        for contract in contracts:
            version = _latest_version(db, contract.id)
            text = (version.content_text if version else "") or ""
            if not text.strip():
                skipped_no_text += 1
                continue
            if not _was_classifier_assigned(contract):
                skipped_confirmed += 1
                continue

            result = contract_classification_service.classify_text(
                text, filename=version.original_filename if version else None
            )
            predicted = result.get("predicted_class")
            if not predicted:
                skipped_no_text += 1
                continue
            new_type = result.get("canonical_class") or predicted
            if new_type == contract.contract_type:
                continue

            changes.append(
                (contract.title, str(contract.contract_type), new_type,
                 result.get("confidence"))
            )
            if args.apply:
                contract.contract_type = new_type
                contract.predicted_contract_type = predicted
                contract.ml_confidence = result.get("confidence")
                contract.ml_model_version = result.get("model_version")
                contract.ml_classified_at = datetime.now(timezone.utc)

        print(f"{len(contracts)} contracts scanned")
        print(
            f"{len(changes)} reclassified, {skipped_confirmed} left as a "
            f"human-confirmed type, {skipped_no_text} without extractable text"
        )
        print()
        for title, old, new, confidence in changes:
            pct = f"{confidence:.2f}" if confidence is not None else "-"
            print(f"  {old:<14} -> {new:<14} p={pct}  {title[:70]}")

        if args.apply:
            db.commit()
            after = Counter(
                str(c.contract_type or "<none>")
                for c in db.query(Contract).all()
            )
            print("\nApplied. Distribution before -> after:")
            for key in sorted(set(before) | set(after)):
                print(f"  {key:<16} {before.get(key, 0):>3} -> {after.get(key, 0):>3}")
        else:
            print("\nDry run. Re-run with --apply to save these changes.")
        print()
        print("Note: a contract whose type was set by hand is never changed.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
