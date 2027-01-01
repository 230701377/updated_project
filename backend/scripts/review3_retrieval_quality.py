"""Part 2 (review fixes 3): retrieval quality old vs new on the real benchmark.

The HNSW speed test used a synthetic corpus with planted targets.  This script
re-runs the *real* 120-question benchmark (80 single-clause, 40 two-clause)
with the old full-scan retrieval and the new SQL + HNSW retrieval, on the same
data, in a disposable database.

Steps
-----
1. Create ``contracts_scale_<YYYYMMDD>_<HHMMSS>`` (allow-list guard before every
   destructive step) and migrate it to head, so the HNSW index exists.
2. Copy the real corpus read-only from the live ``contracts`` database:
   company_profiles, users (password hashes replaced by a placeholder), the
   contract rows, contract_versions and clauses (with embeddings).  Columns
   that point at tables not copied (template, organization, contact, parent)
   are set to NULL; clause retrieval does not use them.
3. Run the saved questions from ``backend/ml/reports/rag_evaluation.json``:
   heading questions (scoped and unscoped), phrase-grounded scoped questions,
   and the 40 two-clause questions (scoped and unscoped) through the same
   split-and-merge path that ``answer_question`` uses.
4. Report Recall@5 and Recall@10, median latency, and per-question rank
   changes (how many gold clauses change rank, how many leave the top 5).
5. Drop the disposable database (also on failure, unless --keep-db).

No live row is written.  Passwords are never logged.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review3_retrieval_quality.py
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlparse, urlunparse

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

RESULTS_DIR = ROOT / "results" / "review-fixes-3"
BENCHMARK = BACKEND / "ml" / "reports" / "rag_evaluation.json"
DB_NAME_RE = re.compile(r"^contracts_scale_\d{8}_\d{6}$")
DEFAULT_COMPANY = "00000000-0000-0000-0000-000000000001"


def guard(name: str) -> str:
    if not isinstance(name, str) or not DB_NAME_RE.match(name):
        raise RuntimeError(
            f"refusing database name {name!r}: must match contracts_scale_<YYYYMMDD>_<HHMMSS>")
    return name


def plain(url: str) -> str:
    return url.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+pg8000://", "postgresql://")


def with_db(url: str, db: str, user: str | None = None,
            password: str | None = None) -> str:
    p = urlparse(url)
    host = p.hostname or "localhost"
    port = f":{p.port}" if p.port else ""
    username = user or p.username or ""
    pw = password if password is not None else (p.password or "")
    netloc = f"{quote(username, safe='')}:{quote(pw, safe='')}@{host}{port}"
    return urlunparse(p._replace(netloc=netloc, path=f"/{db}"))


def redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***").replace(quote(s, safe=""), "***")
    return text


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def summarize(values: list[float]) -> dict:
    return {"n": len(values), "median_ms": round(statistics.median(values), 1),
            "p95_ms": round(p95(values), 1),
            "mean_ms": round(statistics.fmean(values), 1)}


def create_db(base: str, db: str) -> None:
    import psycopg2
    from psycopg2 import sql as pg_sql
    guard(db)
    conn = psycopg2.connect(plain(with_db(base, "postgres")))
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,))
            if cur.fetchone():
                raise RuntimeError(f"database {db} already exists")
            guard(db)
            cur.execute(pg_sql.SQL("CREATE DATABASE {}").format(pg_sql.Identifier(db)))
    finally:
        conn.close()


def drop_db(base: str, db: str) -> None:
    import psycopg2
    from psycopg2 import sql as pg_sql
    guard(db)
    conn = psycopg2.connect(plain(with_db(base, "postgres")))
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            guard(db)
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = %s AND pid <> pg_backend_pid()", (db,))
            guard(db)
            cur.execute(pg_sql.SQL("DROP DATABASE IF EXISTS {}").format(pg_sql.Identifier(db)))
    finally:
        conn.close()


def run_alembic(owner_url: str, secrets: list[str]) -> None:
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.pop("APP_DATABASE_URL", None)
    env["DATABASE_URL"] = owner_url
    env["DB_TENANT_RLS"] = "off"
    proc = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                          cwd=str(BACKEND), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=900)
    if proc.returncode != 0:
        raise RuntimeError("alembic failed: " + redact((proc.stderr or "")[-2000:], secrets))


def copy_corpus(owner_base: str, target_url: str, secrets: list[str]) -> dict:
    """Read the live corpus read-only and load it into the disposable database."""
    import psycopg2

    src_url = plain(owner_base)
    if (urlparse(src_url).path or "").lstrip("/") != "contracts":
        raise SystemExit("refusing: source database must be the live 'contracts' database")
    src = psycopg2.connect(src_url)
    dst = psycopg2.connect(plain(target_url))
    stats = {}
    try:
        with src.cursor() as sc, dst.cursor() as dc:
            # Migration 0021 seeds the default company, so clear it first on this
            # disposable database before copying the live rows.
            dc.execute("DELETE FROM company_profiles")
            sc.execute("SELECT id, name, industry, default_role, settings, is_synthetic, "
                       "created_at, updated_at FROM company_profiles")
            rows = sc.fetchall()
            buf = io.StringIO()
            w = csv.writer(buf)
            for r in rows:
                w.writerow([r[0], r[1], r[2], r[3],
                            json.dumps(r[4]) if r[4] is not None else "{}",
                            r[5], r[6].isoformat(), r[7].isoformat()])
            buf.seek(0)
            dc.copy_expert("COPY company_profiles (id, name, industry, default_role, settings, "
                           "is_synthetic, created_at, updated_at) FROM STDIN WITH (FORMAT csv)", buf)
            stats["company_profiles"] = len(rows)

            sc.execute("SELECT id, email, full_name, role, department, is_active, "
                       "created_at, updated_at, company_id FROM users")
            rows = sc.fetchall()
            buf = io.StringIO()
            w = csv.writer(buf)
            for r in rows:
                w.writerow([r[0], r[1], r[2], "placeholder-not-a-real-hash", r[3], r[4],
                            r[5], r[6].isoformat(), r[7].isoformat(), r[8]])
            buf.seek(0)
            dc.copy_expert("COPY users (id, email, full_name, hashed_password, role, department, "
                           "is_active, created_at, updated_at, company_id) "
                           "FROM STDIN WITH (FORMAT csv)", buf)
            stats["users"] = len(rows)

            sc.execute(
                "SELECT id, title, contract_number, contract_type, status, counterparty, "
                "owner_id, department, value_amount, value_currency, effective_date, "
                "expiration_date, auto_renew, renewal_notice_days, tags, description, "
                "risk_score, risk_level, is_amendment, created_at, updated_at, "
                "processing_status, processing_step, processing_progress, processing_error, "
                "predicted_contract_type, ml_confidence, ml_model_version, ml_classified_at, "
                "contract_user_name, contract_user_email, assigned_user_id, "
                "uploaded_by_user_id, lifecycle_status, analysis_status, approval_status, "
                "current_approval_level, deleted_at, company_id, company_role, is_synthetic "
                "FROM contracts")
            rows = sc.fetchall()
            buf = io.StringIO()
            w = csv.writer(buf)
            for r in rows:
                vals = list(r)
                vals[14] = json.dumps(vals[14]) if vals[14] is not None else "{}"
                for idx in (10, 11, 19, 20, 28, 37):
                    vals[idx] = vals[idx].isoformat() if vals[idx] is not None else None
                w.writerow(vals)
            buf.seek(0)
            dc.copy_expert(
                "COPY contracts (id, title, contract_number, contract_type, status, counterparty, "
                "owner_id, department, value_amount, value_currency, effective_date, "
                "expiration_date, auto_renew, renewal_notice_days, tags, description, "
                "risk_score, risk_level, is_amendment, created_at, updated_at, "
                "processing_status, processing_step, processing_progress, processing_error, "
                "predicted_contract_type, ml_confidence, ml_model_version, ml_classified_at, "
                "contract_user_name, contract_user_email, assigned_user_id, "
                "uploaded_by_user_id, lifecycle_status, analysis_status, approval_status, "
                "current_approval_level, deleted_at, company_id, company_role, is_synthetic) "
                "FROM STDIN WITH (FORMAT csv)", buf)
            stats["contracts"] = len(rows)

            sc.execute("SELECT id, contract_id, version_number, version_label, storage_key, "
                       "original_filename, mime_type, size_bytes, sha256_hash, page_count, "
                       "created_by, created_at FROM contract_versions")
            rows = sc.fetchall()
            buf = io.StringIO()
            w = csv.writer(buf)
            for r in rows:
                vals = list(r)
                vals[11] = vals[11].isoformat() if vals[11] is not None else None
                w.writerow(vals)
            buf.seek(0)
            dc.copy_expert(
                "COPY contract_versions (id, contract_id, version_number, version_label, "
                "storage_key, original_filename, mime_type, size_bytes, sha256_hash, page_count, "
                "created_by, created_at) FROM STDIN WITH (FORMAT csv)", buf)
            stats["contract_versions"] = len(rows)

            sc.execute("SELECT count(*) FROM clauses")
            total = sc.fetchone()[0]
            sc.execute("SELECT id, contract_id, version_id, clause_number, heading, body, "
                       "category, confidence, page_number, start_offset, end_offset, risk_level, "
                       "embedding, created_at, classification_source, needs_review FROM clauses")
            copied = 0
            while True:
                rows = sc.fetchmany(1000)
                if not rows:
                    break
                buf = io.StringIO()
                w = csv.writer(buf)
                for r in rows:
                    vals = list(r)
                    if vals[12] is not None:
                        vec = vals[12]
                        if not isinstance(vec, str):
                            vec = "[" + ",".join(str(float(x)) for x in vec) + "]"
                        vals[12] = vec
                    vals[13] = vals[13].isoformat() if vals[13] is not None else None
                    w.writerow(vals)
                buf.seek(0)
                dc.copy_expert(
                    "COPY clauses (id, contract_id, version_id, clause_number, heading, body, "
                    "category, confidence, page_number, start_offset, end_offset, risk_level, "
                    "embedding, created_at, classification_source, needs_review) "
                    "FROM STDIN WITH (FORMAT csv)", buf)
                copied += len(rows)
            stats["clauses"] = copied
            if copied != total:
                raise RuntimeError(f"copied {copied} clauses, source has {total}")
            dc.execute("ANALYZE clauses")
            dc.execute("ANALYZE contracts")
            dc.execute("ANALYZE contract_versions")
        dst.commit()
    finally:
        src.close()
        dst.close()
    return stats


# ---------------------------------------------------------------------------
# Old retrieval: exact copy of the pre-change retrieve_clauses
# ---------------------------------------------------------------------------
def retrieve_old(db, user, question, contract_ids, top_k=5):
    import numpy as np
    from sqlalchemy import select
    from app.models.models import Clause, Contract
    from app.services.ai.embeddings import dense_scores, encode
    from app.services.ai.rag import _bm25_lexical_scores, _user_can_read, sanitize

    clean_q = sanitize(question, max_len=2000)
    q_vec = encode([clean_q])[0]
    stmt = select(Clause, Contract).join(Contract, Clause.contract_id == Contract.id)
    if contract_ids:
        stmt = stmt.where(Clause.contract_id.in_(contract_ids))
    if user.role == "contract_user":
        stmt = stmt.where(Contract.owner_id == user.id)
    rows = db.execute(stmt).all()
    if not rows:
        return []
    readable = [(clause, contract) for clause, contract in rows
                if _user_can_read(user, contract)]
    lexical = _bm25_lexical_scores(
        clean_q, [((c.heading or ""), (c.body or "")) for c, _ in readable])
    embeddable = [(clause, contract) for clause, contract in readable
                  if clause.embedding is not None]
    score_map: dict = {}
    if embeddable:
        matrix = np.asarray([clause.embedding for clause, _ in embeddable], dtype=np.float32)
        dense = dense_scores(matrix, q_vec)
        score_map = {clause.id: float(score)
                     for (clause, _), score in zip(embeddable, dense)}
    candidates = []
    for (clause, contract), l_score in zip(readable, lexical):
        candidates.append((clause, contract, score_map.get(clause.id, 0.0), l_score))
    dense_sorted = sorted(candidates, key=lambda x: x[2], reverse=True)
    dense_ranks = {item[0].id: rank + 1 for rank, item in enumerate(dense_sorted)}
    lexical_sorted = sorted(candidates, key=lambda x: x[3], reverse=True)
    lexical_ranks = {item[0].id: rank + 1 for rank, item in enumerate(lexical_sorted)}
    k_rrf = 60
    rrf_scored = []
    for clause, contract, d_score, l_score in candidates:
        rrf_score = (1.0 / (k_rrf + dense_ranks[clause.id])) + \
                    (1.0 / (k_rrf + lexical_ranks[clause.id]))
        rrf_scored.append((rrf_score, clause, contract, d_score, l_score))
    rrf_scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    seen_text: set = set()
    per_contract: dict = {}
    min_evidence = min(3, top_k)
    for rrf_score, clause, contract, d_score, l_score in rrf_scored:
        body = clause.body or ""
        fingerprint = re.sub(r"\W+", " ", body[:220].lower()).strip()
        if not fingerprint or fingerprint in seen_text:
            continue
        if (contract_ids is None and len(out) >= min_evidence
                and per_contract.get(contract.id, 0) >= 2):
            continue
        seen_text.add(fingerprint)
        per_contract[contract.id] = per_contract.get(contract.id, 0) + 1
        out.append({"contract_id": contract.id, "clause_id": clause.id})
        if len(out) >= top_k:
            break
    return out


def make_engine(url: str):
    from sqlalchemy import create_engine, event, text
    from sqlalchemy.orm import sessionmaker
    engine = create_engine(url, pool_size=2, max_overflow=2, future=True)
    Sess = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    @event.listens_for(Sess, "after_begin")
    def _set_company(session, transaction, connection):
        cid = session.info.get("company_id")
        if cid:
            connection.execute(text("SELECT set_config('app.company_id', :cid, true)"),
                               {"cid": cid})
    return engine, Sess


def answer_ids(retrieve, db, user, question, contract_ids, decompose, merge) -> tuple[list[str], dict]:
    """Same split-and-merge path answer_question uses (append mode, keep=8)."""
    started = time.perf_counter()
    whole = retrieve(db, user, question, contract_ids, top_k=8)
    parts = decompose(question) if decompose else []
    if len(parts) >= 2:
        components = [retrieve(db, user, part, contract_ids, top_k=4) for part in parts]
        merged = merge(whole, components, 8, mode="append")
    else:
        merged = whole
    elapsed = (time.perf_counter() - started) * 1000.0
    return [b["clause_id"] for b in merged][:8], {"parts": parts, "ms": elapsed}


def rank_of(gold: str, ids: list[str]) -> int | None:
    return ids.index(gold) + 1 if gold in ids else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-name", default=None)
    parser.add_argument("--keep-db", action="store_true")
    parser.add_argument("--drop-only", action="store_true")
    parser.add_argument("--pool", type=int, default=None)
    parser.add_argument("--ef-search", type=int, default=None)
    parser.add_argument("--new-only", action="store_true",
                        help="run only the new system; reuse old results from --reuse-old")
    parser.add_argument("--reuse-old", default=None,
                        help="saved retrieval_quality_old_vs_new.json with old per-question rows")
    parser.add_argument("--out-json", default=None)
    args = parser.parse_args()

    from app.core.config import settings

    owner_base = plain(settings.sqlalchemy_database_uri)
    if not owner_base.startswith("postgresql://"):
        raise SystemExit("needs a PostgreSQL DATABASE_URL")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    db_name = guard(args.db_name or f"contracts_scale_{stamp}")
    owner_url = with_db(owner_base, db_name)
    app_user = settings.APP_DATABASE_USER or "clm_app"
    app_password = settings.APP_DATABASE_PASSWORD or "clm_app_local"
    app_url = with_db(owner_base, db_name, app_user, app_password).replace(
        "postgresql://", "postgresql+psycopg2://", 1)
    secrets = [owner_base, app_url, app_password]

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    if args.pool:
        os.environ["RAG_VECTOR_POOL"] = str(args.pool)
    if args.ef_search:
        os.environ["RAG_HNSW_EF_SEARCH"] = str(args.ef_search)

    if args.drop_only:
        guard(db_name)
        drop_db(owner_base, db_name)
        return 0

    created = False
    try:
        create_db(owner_base, db_name)
        created = True
        run_alembic(owner_url, secrets)
        stats = copy_corpus(owner_base, owner_url, secrets)
        print(f"corpus copied: {stats}")

        from app.services.ai.rag import (retrieve_clauses, _merge_component_blocks,
                                         _decompose_question)
        benchmark = json.loads(BENCHMARK.read_text(encoding="utf-8"))
        single_q = benchmark["rows"]
        cross_q = benchmark["cross_rows"]
        if len(single_q) != 80 or len(cross_q) != 40:
            raise SystemExit("expected 80 single and 40 two-clause questions")

        engine, Sess = make_engine(app_url)
        try:
            db = Sess()
            db.info["company_id"] = DEFAULT_COMPANY
            user = SimpleNamespace(id="00000000-0000-0000-0000-000000000000",
                                   role="admin", company_id=DEFAULT_COMPANY)

            systems = {
                "new_sql_hnsw": (retrieve_clauses, _decompose_question),
            }
            if not args.new_only:
                systems = {
                    "old_full_scan": (retrieve_old, _decompose_question),
                    **systems,
                }
            reused_old = None
            if args.new_only:
                if not args.reuse_old:
                    raise SystemExit("--new-only needs --reuse-old <json>")
                reused_old = json.loads(Path(args.reuse_old).read_text(encoding="utf-8"))
                if "old_full_scan" not in reused_old.get("protocols", {}):
                    raise SystemExit("reuse file has no old_full_scan block")
            out: dict = {
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "database": db_name,
                "task": "Real retrieval benchmark, old full scan vs new SQL + HNSW (review fixes 3, part 2)",
                "database_facts": {
                    "source": "live contracts database, read only; copied into a disposable database",
                    "clauses_copied": stats["clauses"],
                    "contracts_copied": stats["contracts"],
                    "original_report": ("backend/ml/reports/rag_evaluation.json "
                                        "(4438 clauses, 82 contracts on 2026-12-09)"),
                    "note": ("The live corpus has grown since the original report. Both systems "
                             "run on the same copied corpus and the same 120 saved questions, "
                             "so the old-vs-new comparison is paired even though the corpus "
                             "is larger than on 2026-12-09."),
                    "app_role": app_user,
                    "rls": "on, app.company_id = default company",
                    "hnsw_index": "present (migration head applied before both runs)",
                    "vector_pool": os.environ.get("RAG_VECTOR_POOL", "400 (default)"),
                    "hnsw_ef_search": os.environ.get("RAG_HNSW_EF_SEARCH", "400 (default)"),
                },
                "protocols": {},
            }

            clause_to_contract = {}
            from sqlalchemy import text
            for row in db.execute(text("SELECT id, contract_id FROM clauses")).all():
                clause_to_contract[str(row[0])] = str(row[1])
            db.rollback()

            protocols = {
                "heading_unscoped": {"top_k": 10, "kind": "single", "scoped": False},
                "heading_scoped": {"top_k": 10, "kind": "single", "scoped": True},
                "phrase_grounded_scoped": {"top_k": 10, "kind": "phrase", "scoped": True},
                "two_clause_unscoped": {"top_k": 8, "kind": "cross", "scoped": False},
                "two_clause_scoped": {"top_k": 8, "kind": "cross", "scoped": True},
            }

            for system_name, (retrieve, decompose) in systems.items():
                retrieve(db, user, single_q[0]["question"], None, top_k=10)
                db.rollback()
                system_out = {}
                for proto_name, spec in protocols.items():
                    hits5 = hits10 = 0
                    both = one = 0
                    latencies = []
                    per_question = []
                    if spec["kind"] == "cross":
                        for q in cross_q:
                            cid = clause_to_contract.get(q["gold_clause_ids"][0])
                            contract_ids = [cid] if spec["scoped"] else None
                            ids, meta = answer_ids(retrieve, db, user, q["question"],
                                                   contract_ids, decompose,
                                                   _merge_component_blocks)
                            db.rollback()
                            latencies.append(meta["ms"])
                            got = [g in ids for g in q["gold_clause_ids"]]
                            both += int(all(got))
                            one += int(any(got))
                            per_question.append({
                                "question": q["question"],
                                "gold_clause_ids": q["gold_clause_ids"],
                                "retrieved": ids,
                                "parts": meta["parts"],
                                "both_found": all(got),
                                "at_least_one_found": any(got),
                                "ms": round(meta["ms"], 1),
                            })
                    else:
                        for q in single_q:
                            question = (f"Which clause states: {q['gold_phrase']}?"
                                        if spec["kind"] == "phrase" else q["question"])
                            contract_ids = [q["gold_contract_id"]] if spec["scoped"] else None
                            started = time.perf_counter()
                            ids = [b["clause_id"] for b in retrieve(
                                db, user, question, contract_ids, top_k=spec["top_k"])]
                            elapsed = (time.perf_counter() - started) * 1000.0
                            db.rollback()
                            latencies.append(elapsed)
                            rank = rank_of(q["gold_clause_id"], ids)
                            hits5 += int(rank is not None and rank <= 5)
                            hits10 += int(rank is not None and rank <= 10)
                            per_question.append({
                                "question": question,
                                "gold_clause_id": q["gold_clause_id"],
                                "rank": rank,
                                "in_top5": rank is not None and rank <= 5,
                                "in_top10": rank is not None and rank <= 10,
                                "ms": round(elapsed, 1),
                            })
                    n = len(per_question)
                    system_out[proto_name] = {
                        "questions": n,
                        "recall_at_5": round(hits5 / n, 4) if spec["kind"] != "cross" else None,
                        "recall_at_10": round(hits10 / n, 4) if spec["kind"] != "cross" else None,
                        "both_clauses_found": round(both / n, 4) if spec["kind"] == "cross" else None,
                        "at_least_one_found": round(one / n, 4) if spec["kind"] == "cross" else None,
                        "latency": summarize(latencies),
                        "per_question": per_question,
                    }
                out["protocols"][system_name] = system_out
            if reused_old is not None:
                out["protocols"]["old_full_scan"] = reused_old["protocols"]["old_full_scan"]
                out["old_reference_file"] = str(args.reuse_old)

            comparison = {}
            for proto_name, spec in protocols.items():
                old = out["protocols"]["old_full_scan"][proto_name]
                new = out["protocols"]["new_sql_hnsw"][proto_name]
                entry = {
                    "questions": old["questions"],
                    "old": {k: old[k] for k in ("recall_at_5", "recall_at_10",
                                                "both_clauses_found", "at_least_one_found",
                                                "latency")},
                    "new": {k: new[k] for k in ("recall_at_5", "recall_at_10",
                                                "both_clauses_found", "at_least_one_found",
                                                "latency")},
                }
                if spec["kind"] == "cross":
                    a = [r["both_found"] for r in old["per_question"]]
                    b = [r["both_found"] for r in new["per_question"]]
                    entry["both_found_flips"] = {
                        "old_only": sum(1 for x, y in zip(a, b) if x and not y),
                        "new_only": sum(1 for x, y in zip(a, b) if y and not x),
                        "same": sum(1 for x, y in zip(a, b) if x == y),
                    }
                else:
                    rank_changes = improved = worsened = lost_top5 = gained_top5 = 0
                    for ro, rn in zip(old["per_question"], new["per_question"]):
                        qo, qn = ro["rank"], rn["rank"]
                        if qo != qn:
                            rank_changes += 1
                        if qo is not None and qn is not None:
                            if qn < qo:
                                improved += 1
                            elif qn > qo:
                                worsened += 1
                        if qo is not None and qo <= 5 and (qn is None or qn > 5):
                            lost_top5 += 1
                        if (qo is None or qo > 5) and qn is not None and qn <= 5:
                            gained_top5 += 1
                    entry["rank_changes"] = {
                        "gold_rank_changed": rank_changes,
                        "rank_improved": improved,
                        "rank_worsened": worsened,
                        "lost_from_top5": lost_top5,
                        "gained_in_top5": gained_top5,
                        "not_found_in_top10_both": sum(
                            1 for ro, rn in zip(old["per_question"], new["per_question"])
                            if ro["rank"] is None and rn["rank"] is None),
                    }
                comparison[proto_name] = entry
            out["comparison"] = comparison

            out_path = (Path(args.out_json) if args.out_json
                        else RESULTS_DIR / "retrieval_quality_old_vs_new.json")
            out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
            print(json.dumps(comparison, indent=2))
            print(f"wrote {out_path}")
        finally:
            engine.dispose()
    finally:
        if created and not args.keep_db:
            try:
                drop_db(owner_base, db_name)
                print(f"dropped {db_name}")
            except Exception as exc:
                print(f"drop failed: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
