"""Classify a contract document with the trained contract-type model.

Thin CLI over ``app.services.ai.ml_contract_type`` so a document can be
classified without starting the API. PDF and DOCX files go through the same
parser the upload endpoint uses, so the text the model sees is the text the
pipeline would see.

Usage (from backend/):
    python scripts/classify_contract.py ../sample_consulting_agreement.txt
    python scripts/classify_contract.py contract.pdf --json
    python scripts/classify_contract.py --text "Statement of Work ..."
    python scripts/classify_contract.py -            # read stdin

Exit codes: 0 on a prediction, 1 when the model is unavailable or the document
is too short to classify.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.services.ai.ml_contract_type import (  # noqa: E402
    MIN_TEXT_CHARS,
    ml_contract_type_engine,
)


def read_document(path: Path) -> str:
    """Extract text from a supported file, falling back to plain text."""
    suffix = path.suffix.lower()
    if suffix in {".pdf", ".docx", ".doc"}:
        from app.services.parser import parse_document

        text, _, _, _ = parse_document(path.name, path.read_bytes())
        return text
    return path.read_text(encoding="utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, help="Document path, or - for stdin")
    parser.add_argument("--text", help="Raw contract text instead of a file")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--json", action="store_true", help="Print the raw prediction")
    args = parser.parse_args()

    if args.text:
        text = args.text
        source = "<text>"
    elif args.path is None or str(args.path) == "-":
        text = sys.stdin.read()
        source = "<stdin>"
    else:
        if not args.path.exists():
            print(f"File not found: {args.path}", file=sys.stderr)
            return 1
        text = read_document(args.path)
        source = str(args.path)

    if not ml_contract_type_engine.is_available:
        print(
            f"No trained artifact at {ml_contract_type_engine.model_path}. "
            "Run scripts/train_contract_type_model.py first.",
            file=sys.stderr,
        )
        return 1

    prediction = ml_contract_type_engine.predict(text, top_k=args.top_k)
    if prediction is None:
        print(
            f"Document has {len(text.strip())} characters; at least "
            f"{MIN_TEXT_CHARS} are needed to classify it.",
            file=sys.stderr,
        )
        return 1

    needs_review = prediction["confidence"] < ml_contract_type_engine.threshold
    if args.json:
        print(
            json.dumps(
                {
                    "source": source,
                    "chars": len(text.strip()),
                    "threshold": ml_contract_type_engine.threshold,
                    "needs_review": needs_review,
                    "model_version": ml_contract_type_engine.model_version,
                    **prediction,
                },
                indent=2,
            )
        )
        return 0

    print(f"Document     : {source} ({len(text.strip())} chars)")
    print(f"Model        : {prediction['model_version']}")
    print(f"Contract type: {prediction['contract_type']} "
          f"(p={prediction['confidence']:.3f})")
    print(f"Threshold    : {ml_contract_type_engine.threshold:.2f} -> "
          + ("needs human review" if needs_review else "accepted"))
    print("Alternatives :")
    for item in prediction["alternatives"]:
        print(f"  {item['contract_type']:<12} p={item['confidence']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
