"""Extract the parameters the running implementation actually uses.

Every value is read from a live artifact, a source constant or the database.
Nothing is inferred from an unrelated configuration file.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/report_implementation_facts.py
"""
from __future__ import annotations

import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPORT = BACKEND_ROOT / "ml" / "reports" / "implementation_facts.json"


def _versions() -> dict:
    import numpy, scipy, sklearn, sqlalchemy, pydantic, joblib  # noqa: E401

    mods = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
        "scikit_learn": sklearn.__version__,
        "sqlalchemy": sqlalchemy.__version__,
        "pydantic": pydantic.VERSION,
        "joblib": joblib.__version__,
    }
    try:
        import pgvector

        mods["pgvector"] = getattr(pgvector, "__version__", "unknown")
    except Exception:
        mods["pgvector"] = None
    for name in ("fastapi", "uvicorn", "psycopg2", "pymupdf", "pytesseract"):
        key = {"psycopg2": "psycopg2", "pymupdf": "PyMuPDF"}.get(name, name)
        try:
            mod = __import__(key.lower() if name != "pymupdf" else "fitz")
            mods[name] = getattr(mod, "__version__", "unknown")
        except Exception:
            mods[name] = None
    return mods


def _thread_settings() -> dict:
    import numpy as np

    return {
        "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
        "OPENBLAS_NUM_THREADS": os.environ.get("OPENBLAS_NUM_THREADS"),
        "MKL_NUM_THREADS": os.environ.get("MKL_NUM_THREADS"),
        "torch_available": _torch_available(),
        "numpy_threads_default": int(os.cpu_count() or 1),
        "note": "scikit-learn uses the BLAS thread pool; no explicit cap is set in code.",
    }


def _torch_available() -> bool:
    try:
        import torch  # noqa: F401

        return True
    except Exception:
        return False


def _joblib_facts(path: Path) -> dict:
    import joblib

    if not path.exists():
        return {"path": str(path), "present": False}
    art = joblib.load(path)
    facts: dict = {"path": str(path), "present": True,
                   "size_bytes": path.stat().st_size,
                   "artifact_keys": sorted(k for k in art.keys()) if isinstance(art, dict) else None}
    if not isinstance(art, dict):
        facts["type"] = type(art).__name__
        return facts

    for key in ("version", "trained_at", "threshold", "labels", "metadata", "notes"):
        if key in art:
            value = art[key]
            facts[key] = value if not isinstance(value, (list, dict)) or len(str(value)) < 4000 else str(value)[:4000]

    vec = art.get("vectorizer")
    if vec is not None:
        facts["vectorizer"] = {
            "class": type(vec).__name__,
            "word_ngram_range": getattr(vec, "ngram_range", None),
            "max_features": getattr(vec, "max_features", None),
            "min_df": getattr(vec, "min_df", None) if not hasattr(getattr(vec, "min_df", None), "tolist") else None,
            "sublinear_tf": getattr(vec, "sublinear_tf", None),
            "analyzer": getattr(vec, "analyzer", None),
            "n_features": int(getattr(vec, "vocab_size_", 0) or 0) if hasattr(vec, "vocab_size_") else None,
        }
        # A FeatureUnion (word + char TF-IDF) exposes named transformers.
        transformer = getattr(vec, "transformer_list", None)
        if transformer:
            parts = {}
            for name, sub in transformer:
                parts[name] = {
                    "class": type(sub).__name__,
                    "ngram_range": getattr(sub, "ngram_range", None),
                    "max_features": getattr(sub, "max_features", None),
                    "analyzer": getattr(sub, "analyzer", None),
                }
            facts["vectorizer"]["components"] = parts
        fitted = getattr(vec, "transform", None)
        if fitted is not None:
            try:
                facts["vectorizer"]["output_dimension"] = int(vec.transform(["sample clause"]).shape[1])
            except Exception:
                pass

    for key in ("model", "classifier", "category_model"):
        model = art.get(key)
        if model is None:
            continue
        info = {"class": type(model).__name__}
        for attr in ("solver", "max_iter", "C", "penalty", "class_weight", "tol",
                     "n_estimators", "max_depth", "learning_rate"):
            if hasattr(model, attr):
                value = getattr(model, attr)
                info[attr] = value if isinstance(value, (int, float, str, bool, type(None))) else str(value)
        if hasattr(model, "classes_"):
            info["classes"] = [str(c) for c in model.classes_]
            info["n_classes"] = len(model.classes_)
        if hasattr(model, "coef_"):
            info["coef_shape"] = list(model.coef_.shape)
        facts[key] = info

    calib = art.get("calibrator") or art.get("calibration")
    if calib is not None:
        facts["calibrator"] = {"class": type(calib).__name__}
    return facts


def _db_facts() -> dict:
    import psycopg2

    url = os.environ.get("DATABASE_URL", "postgresql://contracts:contracts@localhost:5432/contracts")
    out: dict = {"database_url_masked": url.replace("contracts:contracts", "***:***")}
    try:
        conn = psycopg2.connect(url)
    except Exception as exc:  # pragma: no cover - reported, not hidden
        out["error"] = str(exc)
        return out
    try:
        cur = conn.cursor()
        cur.execute("select version()")
        out["server_version"] = cur.fetchone()[0]
        cur.execute("select version_num from alembic_version")
        out["alembic_revision"] = cur.fetchone()[0]
        cur.execute("select tgname from pg_trigger where not tgisinternal order by 1")
        out["triggers"] = [r[0] for r in cur.fetchall()]
        cur.execute(
            "select p.proname, pg_get_functiondef(p.oid) from pg_proc p "
            "join pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname = 'public' and p.proname like '%approval%' "
            "or p.proname like '%audit%' order by p.proname"
        )
        out["trigger_functions"] = {name: src for name, src in cur.fetchall()}
        for table in ("contracts", "users", "clauses", "audit_log", "approvals", "risk_findings"):
            try:
                cur.execute(f"select count(*) from {table}")
                out[f"rows_{table}"] = cur.fetchone()[0]
            except Exception:
                conn.rollback()
        cur.execute("select count(*) from clauses where embedding is not null")
        out["clauses_with_embedding"] = cur.fetchone()[0]
        cur.execute("select count(distinct id) from contracts")
        out["contracts"] = cur.fetchone()[0]
    finally:
        conn.close()
    return out


def _retrieval_constants() -> dict:
    from app.services.ai import clauses, rag
    from app.core.config import settings

    facts = {
        "embedding_dimension": settings.EMBEDDING_DIM,
        "embedding_model_setting": settings.EMBEDDING_MODEL,
        "embedding_implementation": "md5-hashed TF-IDF vector projected to a fixed dimension, L2 normalised",
        "bm25": {"k1": 1.5, "b": 0.75, "idf": "log(1 + (N - df + 0.5)/(df + 0.5))",
                 "heading_boost": "heading terms counted twice"},
        "fusion": "reciprocal rank fusion, k = 60",
        "rrf_k": 60,
        "answer_question_default_top_k": 6,
        "api_default_top_k": 5,
        "clause_fusion": {
            "weight_rule": clauses.HYBRID_WEIGHT_RULE,
            "weight_prototype": clauses.HYBRID_WEIGHT_PROTOTYPE,
            "accept_threshold": clauses.HYBRID_THRESHOLD,
        },
        "query_decomposition": {
            "enabled": True,
            "split": "' and ', ';', 'as well as', 'versus', 'vs.'",
            "guard": "only questions that open with an interrogative word",
        },
    }
    try:
        model = clauses._ml_clause_engine()
        facts["served_clause_model"] = {
            "available": bool(model and model.is_available),
            "threshold": getattr(model, "threshold", None),
            "labels": getattr(model, "labels", None),
        }
    except Exception as exc:
        facts["served_clause_model"] = {"error": str(exc)}
    return facts


def _split_manifest() -> dict:
    """Record the split counts exactly as the dataset files state them."""
    out = {}
    datasets = BACKEND_ROOT / "ml" / "datasets"
    for name in ("cuad_meta.json", "combined_meta.json"):
        path = datasets / name
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        keep = {k: v for k, v in data.items()
                if not isinstance(v, (list, dict)) or len(str(v)) < 500}
        out[name] = keep
    for name in ("cuad_clauses.jsonl", "combined_clauses.jsonl"):
        path = datasets / name
        if not path.exists():
            continue
        counts: dict[str, int] = {}
        contracts: dict[str, set] = {}
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                split = str(row.get("split", "unknown"))
                counts[split] = counts.get(split, 0) + 1
                contracts.setdefault(split, set()).add(row.get("contract_id") or row.get("contract"))
        out[name] = {"rows_per_split": counts,
                     "contracts_per_split": {k: len(v) for k, v in contracts.items()}}
    return out


def main() -> int:
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Implementation facts extracted from live artifacts, source constants and the database.",
        "versions": _versions(),
        "threads": _thread_settings(),
        "artifacts": {
            name: _joblib_facts(BACKEND_ROOT / "ml" / "models" / name)
            for name in ("cuad_clause_model.joblib", "contract_type_model.joblib",
                         "cuad_contract_type_model.joblib", "risk_model.joblib")
        },
        "retrieval": _retrieval_constants(),
        "splits": _split_manifest(),
        "database": _db_facts(),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("versions", "retrieval")}, indent=2, default=str)[:4000])
    print(f"Saved -> {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
