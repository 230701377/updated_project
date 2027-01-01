"""Report current static project counts (tables, route entries, roles, categories).

Usage (from backend/):
    .venv/Scripts/python.exe scripts/report_static_counts.py \
        --out ../results/task-i-reconcile/06_static_counts.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.db.session import Base  # noqa: E402
import app.models.models  # noqa: E402,F401
from app.main import app  # noqa: E402
from app.services.ai.clauses import CATEGORIES  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    routes = list(app.routes)
    http = [r for r in routes if getattr(r, "methods", None)]
    websocket = [r for r in routes if r.__class__.__name__ == "APIWebSocketRoute"]
    paths = {getattr(r, "path", "") for r in routes}

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "orm_tables": len(Base.metadata.tables),
        "route_entries_total": len(routes),
        "http_route_entries": len(http),
        "websocket_routes": len(websocket),
        "unique_paths": len(paths),
        "clause_categories": len(CATEGORIES),
        "note": "Counted from the live FastAPI app and SQLAlchemy metadata.",
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
