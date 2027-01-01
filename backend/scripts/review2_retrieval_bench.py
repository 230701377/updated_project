"""Part A: unscoped retrieval benchmark on a disposable 30,000-clause database.

What it does
------------
1. Creates ``contracts_scale_<YYYYMMDD>_<HHMMSS>`` (allow-list guarded before
   every destructive call) and migrates it to 0027 (the live head, without the
   new HNSW index).
2. Loads a synthetic corpus as the owner role: 3,000 contracts x 10 clauses =
   30,000 clauses in company A (the default company), plus 200 contracts x 10 =
   2,000 keyword-stuffed distractor clauses in company B. Clause embeddings
   come from the local hashed encoder (app.services.ai.embeddings.encode).
3. "Before": times the original full-scan retrieval (a copy of the pre-change
   retrieve_clauses) over 20 queries, unscoped and scoped, as clm_app with
   RLS on. Saves median/p95 and the exact top-10 reference lists to
   results/review-fixes-2/retrieval_before.json.
4. Runs ``alembic upgrade head`` (applies 0028_clause_embedding_hnsw), captures
   EXPLAIN (ANALYZE, BUFFERS) plans as clm_app, then repeats the same timings
   with the new SQL vector retrieval, checks recall@10 against the reference
   lists, checks k rows and company filtering, and saves retrieval_after.json.
5. Checks downgrade/upgrade reversibility of the index, then drops the
   disposable database (also on failure, unless --keep-db/--resume-after).

Never touches the live ``contracts`` database. Passwords are never logged.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review2_retrieval_bench.py
    # tune after-only on an existing kept scale DB:
    .venv/Scripts/python.exe scripts/review2_retrieval_bench.py --resume-after --db-name contracts_scale_...
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlparse, urlunparse

BACKEND_DIR = Path(__file__).resolve().parents[1]
RESULTS_DIR = BACKEND_DIR.parent / "results" / "review-fixes-2"
sys.path.insert(0, str(BACKEND_DIR))

DB_NAME_RE = re.compile(r"^contracts_scale_\d{8}_\d{6}$")
DEFAULT_COMPANY = "00000000-0000-0000-0000-000000000001"
COMPANY_B = "11111111-1111-1111-1111-111111111111"
BENCH_USER_ID = "22222222-2222-2222-2222-222222222222"
NS = uuid.UUID("7d3f6c1e-5b0a-4c2d-9e8f-0a1b2c3d4e5f")

COMPANY_A_CONTRACTS = 3000
CLAUSES_PER_CONTRACT = 10
COMPANY_B_CONTRACTS = 200
TOP_K = 10
QUERY_COUNT = 20
SCOPED_CONTRACT_INDEX = 42  # contract 43, clauses cover topics 0..9
POOL_DEFAULT = 400

TOPICS = [
    ("limitation_of_liability", "Limitation of liability",
     "Each party's aggregate liability under this agreement is limited to {cap} percent of the total fees paid in the twelve months before the claim, and excludes indirect or consequential loss."),
    ("termination", "Termination for material breach",
     "Either party may terminate this agreement immediately for material breach if the breach remains uncured for {days} days after written notice."),
    ("confidentiality", "Confidentiality",
     "The receiving party must keep confidential information secret and the confidentiality obligations survive termination for {years} years."),
    ("indemnification", "Indemnification",
     "The supplier shall indemnify and hold harmless the customer against third party claims arising from the services."),
    ("payment_terms", "Payment terms",
     "The customer shall pay each undisputed invoice within {days} days of receipt by bank transfer."),
    ("governing_law", "Governing law and jurisdiction",
     "This agreement is governed by the laws of {state} and the courts of {city} have exclusive jurisdiction."),
    ("assignment", "Assignment",
     "Neither party may assign this agreement without prior written consent, except to an affiliate in a merger."),
    ("data_protection", "Data protection",
     "The processor shall process personal data only on documented instructions and shall notify the controller of any data breach within {hours} hours."),
    ("warranty", "Warranty",
     "The supplier warrants that the deliverables are free from defects for {months} months after acceptance."),
    ("force_majeure", "Force majeure",
     "Neither party is liable for delay caused by force majeure events beyond its reasonable control, including flood or earthquake."),
    ("ip_license", "Intellectual property licence",
     "The supplier grants a non-exclusive licence to use the software and all intellectual property remains with the supplier."),
    ("auto_renewal", "Automatic renewal",
     "This agreement renews automatically for successive twelve month terms unless either party gives {days} days notice of non renewal."),
    ("non_compete", "Non-compete",
     "During the term and for {months} months after, the supplier shall not compete with the customer in the same market."),
    ("audit_rights", "Audit rights",
     "The customer may audit the supplier's records and books once per year on {days} days written notice."),
    ("insurance", "Insurance",
     "The supplier shall maintain commercial general liability insurance with a minimum limit of {amount} dollars."),
    ("disputes", "Dispute resolution",
     "Any dispute shall first be referred to mediation in {city} before litigation or arbitration."),
    ("taxes", "Taxes",
     "All fees are exclusive of taxes and the customer is responsible for sales tax and withholding tax."),
    ("subcontracting", "Subcontracting",
     "The supplier may not subcontract any obligation without the customer's prior written approval."),
    ("delivery", "Delivery",
     "The supplier shall deliver the equipment by {days} days after the effective date and time is of the essence."),
    ("publicity", "Publicity",
     "Neither party may use the other party's name in publicity or press releases without prior written approval."),
]

# Each query has 10 planted target clauses in company A that carry a unique
# project codename plus the query phrase. Those 10 clauses are the clear top-10
# reference answer, so recall@10 measures the ANN index and not tie-breaking
# among thousands of identical template clauses.
MARKERS = [
    "Atlas", "Beacon", "Cobalt", "Delta", "Ember", "Falcon", "Granite",
    "Harbor", "Indigo", "Jasper", "Kestrel", "Lantern", "Meridian",
    "Nimbus", "Onyx", "Pinnacle", "Quartz", "Riviera", "Summit", "Tempest",
]
PHRASES = [
    "aggregate liability cap for indirect or consequential loss",
    "termination for material breach after written notice",
    "confidentiality obligations after termination",
    "indemnity for third party claims",
    "payment term for undisputed invoices",
    "governing law and exclusive jurisdiction",
    "assignment consent for a merger",
    "data breach notification time",
    "warranty period for defects in deliverables",
    "force majeure events excusing delay",
    "intellectual property ownership and software licence",
    "automatic renewal and notice of non renewal",
    "non-compete restriction after the term",
    "audit rights for supplier records",
    "insurance coverage and minimum limit",
    "mediation before litigation for a dispute",
    "sales tax and withholding tax on fees",
    "subcontracting approval",
    "equipment delivery after the effective date",
    "press releases and publicity approval",
]
QUERIES = [
    (TOPICS[g][0], f"What are the {PHRASES[g]} for Project {MARKERS[g]}?")
    for g in range(20)
]


def _marker_map() -> dict:
    mapping = {}
    for g, (marker, phrase) in enumerate(zip(MARKERS, PHRASES)):
        parity = 0 if g < 10 else 1
        for k in range(10):
            contract_idx = 2 * k + parity
            clause_idx = g % 10
            mapping[(contract_idx, clause_idx)] = (marker, phrase)
    return mapping


MARKER_MAP = _marker_map()

# Synthetic context words make every clause embedding distinct (no exact
# duplicate vectors), so the HNSW graph is not built from thousands of copies
# of the same vector.
_SYL1 = ["bal", "cor", "drav", "fen", "gal", "hel", "jor", "kal", "lom",
         "mor", "nav", "orv", "pel", "quin", "rav", "sol", "tor", "ulm",
         "var", "wen", "xan", "yor", "zel", "bri", "cly", "dun", "esk"]
_SYL2 = ["dor", "lan", "mer", "nis", "ora", "ric", "sen", "tav", "vin",
         "wick", "zen", "bex", "dal", "fay", "gil", "hon", "kis", "lup",
         "mor", "nex", "pol", "quen", "ryn", "sor", "tul", "ver", "wyn"]
VOCAB = [f"{a}{b}{i:02d}" for i, (a, b) in enumerate(
    (a, b) for a in _SYL1 for b in _SYL2)]


def _marker_clause_ids() -> list[list[str]]:
    out = []
    for g in range(20):
        parity = 0 if g < 10 else 1
        ids = []
        for k in range(10):
            ci = 2 * k + parity
            cj = g % 10
            ids.append(str(uuid.uuid5(NS, f"clause:A:{ci}:{cj}")))
        out.append(ids)
    return out


STATES = [("Delaware", "Wilmington"), ("New York", "New York"),
          ("California", "San Francisco"), ("Texas", "Austin"),
          ("England", "London")]

KEYWORD_STUFF = (
    "liability cap indirect consequential loss material breach written notice "
    "confidentiality obligations survive termination indemnify third party "
    "claims undisputed invoices governing law exclusive jurisdiction assign "
    "merger written consent data breach notify data protection warranty "
    "defects deliverables force majeure flood earthquake intellectual property "
    "licence software automatic renewal non renewal non-compete restriction "
    "audit records books insurance general liability coverage mediation "
    "disputes litigation sales tax withholding tax subcontract approval "
    "deliver equipment effective date publicity press releases"
)


def guard_db_name(name: str) -> str:
    if not isinstance(name, str) or not DB_NAME_RE.match(name):
        raise RuntimeError(
            f"refusing database name {name!r}: must match "
            "contracts_scale_<YYYYMMDD>_<HHMMSS>"
        )
    return name


def _plain(url: str) -> str:
    return url.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+pg8000://", "postgresql://")


def _with_db(url: str, db_name: str, user: str | None = None,
             password: str | None = None) -> str:
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    username = user or parsed.username or ""
    pw = password if password is not None else (parsed.password or "")
    netloc = f"{quote(username, safe='')}:{quote(pw, safe='')}@{host}{port}"
    return urlunparse(parsed._replace(netloc=netloc, path=f"/{db_name}"))


def _redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
            text = text.replace(quote(secret, safe=""), "***")
    return text


def _vec_literal(vec) -> str:
    return "[" + ",".join(f"{float(x):.6g}" for x in vec) + "]"


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[idx]


def _summary(values: list[float]) -> dict:
    return {
        "n": len(values),
        "median_ms": round(statistics.median(values), 3),
        "p95_ms": round(_p95(values), 3),
        "min_ms": round(min(values), 3),
        "max_ms": round(max(values), 3),
        "mean_ms": round(statistics.fmean(values), 3),
        "p95_method": "nearest-rank on sorted samples",
    }


class Bench:
    def __init__(self, log_path: Path, secrets: list[str]):
        self.log_path = log_path
        self.log_lines: list[str] = []
        self.secrets = secrets
        log_path.parent.mkdir(parents=True, exist_ok=True)

    def say(self, msg: str = "") -> None:
        text = _redact(str(msg), self.secrets)
        self.log_lines.append(text)
        print(text, flush=True)
        self.flush()

    def flush(self) -> None:
        self.log_path.write_text("\n".join(self.log_lines) + "\n", encoding="utf-8")


def run_alembic(owner_url: str, args: list[str], secrets: list[str], bench: Bench,
                label: str) -> float:
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.pop("APP_DATABASE_URL", None)
    env["DATABASE_URL"] = owner_url
    env["DB_TENANT_RLS"] = "off"
    cmd = [sys.executable, "-m", "alembic", *args]
    start = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(BACKEND_DIR), env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=900)
    elapsed = round(time.perf_counter() - start, 2)
    bench.say(f"alembic {label}: exit {proc.returncode} in {elapsed}s")
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if out:
        bench.say("  " + out.replace("\n", "\n  "))
    if err and proc.returncode != 0:
        bench.say("  [stderr] " + err.replace("\n", "\n  "))
    if proc.returncode != 0:
        raise RuntimeError(f"alembic {label} failed: {_redact(err, secrets)}")
    return elapsed


def connect_owner(owner_url: str):
    import psycopg2
    return psycopg2.connect(_plain(owner_url))


def create_database(owner_base: str, db_name: str, bench: Bench) -> None:
    guard_db_name(db_name)
    import psycopg2
    from psycopg2 import sql as pg_sql
    conn = psycopg2.connect(_plain(_with_db(owner_base, "postgres")))
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if cur.fetchone():
                raise RuntimeError(f"database {db_name} already exists")
            guard_db_name(db_name)
            cur.execute(pg_sql.SQL("CREATE DATABASE {}").format(pg_sql.Identifier(db_name)))
        bench.say(f"created disposable database {db_name}")
    finally:
        conn.close()


def drop_database(owner_base: str, db_name: str, bench: Bench) -> None:
    guard_db_name(db_name)
    import psycopg2
    from psycopg2 import sql as pg_sql
    conn = psycopg2.connect(_plain(_with_db(owner_base, "postgres")))
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            guard_db_name(db_name)
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()", (db_name,))
            guard_db_name(db_name)
            cur.execute(pg_sql.SQL("DROP DATABASE IF EXISTS {}").format(pg_sql.Identifier(db_name)))
        bench.say(f"dropped disposable database {db_name}")
    finally:
        conn.close()


def _topic_values(topic_idx: int, contract_idx: int) -> dict:
    days = 10 + (contract_idx % 5) * 5
    months = 6 + (contract_idx % 4) * 3
    state, city = STATES[contract_idx % len(STATES)]
    return {
        "cap": 100 + (contract_idx % 5) * 25,
        "days": 30 + (contract_idx % 3) * 15 if topic_idx == 4 else (
            15 + (contract_idx % 4) * 5 if topic_idx == 1 else days),
        "years": 2 + contract_idx % 4,
        "hours": 24 + (contract_idx % 3) * 12,
        "months": months,
        "amount": 1000000 + (contract_idx % 5) * 500000,
        "state": state,
        "city": city,
    }


def _clause_text(company: str, contract_idx: int, clause_idx: int) -> tuple:
    topic_idx = (contract_idx * CLAUSES_PER_CONTRACT + clause_idx) % len(TOPICS)
    category, heading, template = TOPICS[topic_idx]
    ref = f"SCALE-{company}-{contract_idx:05d}"
    prefix = f"[{ref}/{clause_idx:02d}] "
    if company == "A" and (contract_idx, clause_idx) in MARKER_MAP:
        marker, phrase = MARKER_MAP[(contract_idx, clause_idx)]
        prefix += (f"Project {marker} {phrase}. "
                   f"Project {marker} {phrase}. ")
    body = prefix + template.format(**_topic_values(topic_idx, contract_idx))
    rng = random.Random(f"clause-context:{company}:{contract_idx}:{clause_idx}")
    body += " " + " ".join(rng.sample(VOCAB, 8)) + "."
    if company == "B":
        body += " " + KEYWORD_STUFF + "."
    return ref, category, heading, body


def load_corpus(owner_url: str, bench: Bench) -> dict:
    from app.services.ai.embeddings import encode

    conn = connect_owner(owner_url)
    stats = {}
    try:
        with conn.cursor() as cur:
            now = datetime.now(timezone.utc)
            cur.execute("SELECT id FROM company_profiles WHERE id = %s", (DEFAULT_COMPANY,))
            if not cur.fetchone():
                cur.execute(
                    "INSERT INTO company_profiles (id, name, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s)",
                    (DEFAULT_COMPANY, "Default Company", now, now))
            cur.execute(
                "INSERT INTO company_profiles (id, name, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (COMPANY_B, "Scale Distractor Company", now, now))
            cur.execute(
                "INSERT INTO users (id, email, full_name, hashed_password, role, company_id) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (BENCH_USER_ID, "scale-bench@example.invalid", "Scale Bench",
                 "not-a-real-password-hash", "admin", DEFAULT_COMPANY))
        conn.commit()

        tmpdir = Path(tempfile.mkdtemp(prefix="clm_scale_"))
        try:
            def copy_rows(cols: str, rows_iter) -> None:
                path = tmpdir / f"part_{uuid.uuid4().hex}.csv"
                with path.open("w", encoding="utf-8", newline="") as fh:
                    writer = csv.writer(fh, quoting=csv.QUOTE_MINIMAL)
                    for row in rows_iter:
                        writer.writerow(row)
                with path.open("r", encoding="utf-8", newline="") as fh:
                    with conn.cursor() as cur:
                        cur.copy_expert(
                            f"COPY {cols} FROM STDIN WITH (FORMAT csv)", fh)
                conn.commit()
                path.unlink(missing_ok=True)

            contracts_rows = []
            versions_rows = []
            metadata = []
            for company, n_contracts, prefix in (
                    ("A", COMPANY_A_CONTRACTS, DEFAULT_COMPANY),
                    ("B", COMPANY_B_CONTRACTS, COMPANY_B)):
                for i in range(n_contracts):
                    cid = str(uuid.uuid5(NS, f"contract:{company}:{i}"))
                    vid = str(uuid.uuid5(NS, f"version:{company}:{i}"))
                    ref = f"SCALE-{company}-{i:05d}"
                    contracts_rows.append([
                        cid, f"Scale Contract {company}-{i:05d}", ref,
                        "services_agreement", "active", prefix, BENCH_USER_ID])
                    versions_rows.append([
                        vid, cid, 1, f"scale/{ref}.txt", "0" * 64, BENCH_USER_ID])
                    metadata.append((company, i, cid, vid, ref))

            copy_rows(
                "contracts (id, title, contract_number, contract_type, status, "
                "company_id, owner_id)",
                iter(contracts_rows))
            copy_rows(
                "contract_versions (id, contract_id, version_number, storage_key, "
                "sha256_hash, created_by)",
                iter(versions_rows))

            # Embeddings + clause COPY in chunks to keep memory bounded.
            chunk_size = 1000
            clause_count = 0
            for start in range(0, len(metadata), chunk_size):
                chunk = metadata[start:start + chunk_size]
                texts = []
                rows_meta = []
                for company, i, cid, vid, ref in chunk:
                    for j in range(CLAUSES_PER_CONTRACT):
                        _, category, heading, body = _clause_text(company, i, j)
                        texts.append(body)
                        rows_meta.append((company, i, j, cid, vid, category, heading, body))
                vectors = encode(texts)
                clause_rows = []
                for (company, i, j, cid, vid, category, heading, body), vec in zip(rows_meta, vectors):
                    clause_id = str(uuid.uuid5(NS, f"clause:{company}:{i}:{j}"))
                    clause_rows.append([
                        clause_id, cid, vid, f"{j + 1}", heading, body, category,
                        _vec_literal(vec)])
                    if company == "A":
                        clause_count += 1
                    # sanity: value stays inside 0..1 range after normalisation
                copy_rows(
                    "clauses (id, contract_id, version_id, clause_number, heading, "
                    "body, category, embedding)",
                    iter(clause_rows))

            with conn.cursor() as cur:
                cur.execute("ANALYZE clauses")
                cur.execute("ANALYZE contracts")
                cur.execute("ANALYZE contract_versions")
                cur.execute("SELECT count(*) FROM clauses")
                stats["total_clauses"] = cur.fetchone()[0]
                cur.execute(
                    "SELECT count(*) FROM clauses c JOIN contracts ct "
                    "ON ct.id = c.contract_id WHERE ct.company_id = %s", (DEFAULT_COMPANY,))
                stats["company_a_clauses"] = cur.fetchone()[0]
                cur.execute(
                    "SELECT count(*) FROM clauses c JOIN contracts ct "
                    "ON ct.id = c.contract_id WHERE ct.company_id = %s", (COMPANY_B,))
                stats["company_b_clauses"] = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM contracts")
                stats["total_contracts"] = cur.fetchone()[0]
            conn.commit()
        finally:
            for f in tmpdir.glob("*"):
                f.unlink(missing_ok=True)
            tmpdir.rmdir()
    finally:
        conn.close()
    bench.say(f"loaded corpus: {stats}")
    return stats


def make_session_factory(url: str):
    from sqlalchemy import create_engine, event, text
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(url, pool_size=2, max_overflow=2, future=True)

    class _Sess(sessionmaker):
        pass

    Sess = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    @event.listens_for(Sess, "after_begin")
    def _set_company(session, transaction, connection):
        cid = session.info.get("company_id")
        if cid:
            connection.execute(
                text("SELECT set_config('app.company_id', :cid, true)"), {"cid": cid})

    return engine, Sess


def open_session(Sess, company_id: str):
    s = Sess()
    s.info["company_id"] = company_id
    return s


def retrieve_before(db, user, question, contract_ids, top_k=5):
    """Exact copy of the pre-change retrieve_clauses (full scan + Python)."""
    import numpy as np
    import re as _re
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
        clean_q,
        [((c.heading or ""), (c.body or "")) for c, _ in readable],
    )
    embeddable = [(clause, contract)
                  for clause, contract in readable if clause.embedding is not None]
    score_map: dict = {}
    if embeddable:
        matrix = np.asarray([clause.embedding for clause, _ in embeddable],
                            dtype=np.float32)
        dense = dense_scores(matrix, q_vec)
        score_map = {clause.id: float(score)
                     for (clause, _), score in zip(embeddable, dense)}
    candidates = []
    for (clause, contract), l_score in zip(readable, lexical):
        d_score = score_map.get(clause.id, 0.0)
        candidates.append((clause, contract, d_score, l_score))
    dense_sorted = sorted(candidates, key=lambda x: x[2], reverse=True)
    dense_ranks = {item[0].id: rank + 1 for rank, item in enumerate(dense_sorted)}
    lexical_sorted = sorted(candidates, key=lambda x: x[3], reverse=True)
    lexical_ranks = {item[0].id: rank + 1 for rank, item in enumerate(lexical_sorted)}
    k_rrf = 60
    rrf_scored = []
    for clause, contract, d_score, l_score in candidates:
        r_dense = dense_ranks[clause.id]
        r_lexical = lexical_ranks[clause.id]
        rrf_score = (1.0 / (k_rrf + r_dense)) + (1.0 / (k_rrf + r_lexical))
        rrf_scored.append((rrf_score, clause, contract, d_score, l_score))
    rrf_scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    seen_text: set = set()
    per_contract: dict = {}
    min_evidence = min(3, top_k)
    for rrf_score, clause, contract, d_score, l_score in rrf_scored:
        body = clause.body or ""
        fingerprint = _re.sub(r"\W+", " ", body[:220].lower()).strip()
        if not fingerprint or fingerprint in seen_text:
            continue
        if (contract_ids is None and len(out) >= min_evidence
                and per_contract.get(contract.id, 0) >= 2):
            continue
        seen_text.add(fingerprint)
        per_contract[contract.id] = per_contract.get(contract.id, 0) + 1
        out.append({
            "contract_id": contract.id,
            "clause_id": clause.id,
            "heading": clause.heading or clause.clause_number,
            "score": round(float(d_score if d_score > 0 else rrf_score * 10), 3),
            "rrf_score": round(float(rrf_score), 4),
            "dense_score": round(float(d_score), 3),
            "lexical_score": round(float(l_score), 3),
            "citation": f"{contract.title} - {clause.heading or 'Clause'}",
        })
        if len(out) >= top_k:
            break
    return out


def _contract_ids_for(company: str, n: int) -> list[str]:
    return [str(uuid.uuid5(NS, f"contract:{company}:{i}")) for i in range(n)]


def measure(retrieve_fn, db, user, queries, contract_ids, top_k: int, bench: Bench,
            label: str) -> dict:
    # Warm-up call (not measured) to warm shared buffers and imports.
    warm = retrieve_fn(db, user, queries[0]["question"], contract_ids, top_k=top_k)
    db.rollback()
    timings = []
    per_query = []
    for idx, q in enumerate(queries):
        topic = q["topic"]
        question = q["question"]
        t0 = time.perf_counter()
        result = retrieve_fn(db, user, question, contract_ids, top_k=top_k)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        db.rollback()
        timings.append(elapsed_ms)
        per_query.append({
            "query_id": idx + 1,
            "topic": topic,
            "question": question,
            "elapsed_ms": round(elapsed_ms, 3),
            "returned": len(result),
            "top": [
                {k: r.get(k) for k in (
                    "clause_id", "contract_id", "heading", "score", "rrf_score",
                    "dense_score", "lexical_score", "citation")}
                for r in result[:top_k]
            ],
        })
    summary = _summary(timings)
    bench.say(f"{label}: n={summary['n']} median={summary['median_ms']}ms "
              f"p95={summary['p95_ms']}ms min={summary['min_ms']}ms "
              f"max={summary['max_ms']}ms returned_counts="
              f"{sorted({q['returned'] for q in per_query})}")
    return {
        "warmup_query": queries[0]["question"],
        "warm_cache_note": (
            "Shared buffers and Python imports were warmed by one unmeasured "
            "call on query 1 before the 20 measured calls; one session/connection "
            "was reused; timing covers retrieve_clauses() only, not commit."),
        "summary": summary,
        "per_query": per_query,
    }


def explain_vector(db, question_vec_literal: str, company_id: str,
                   contract_ids: list[str] | None, limit: int) -> dict:
    from sqlalchemy import text
    with db.begin_nested():
        db.execute(text("SET LOCAL hnsw.ef_search = 400"))
        db.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        db.execute(text("SET LOCAL hnsw.max_scan_tuples = 100000"))
    params = {"q": question_vec_literal, "cid": company_id, "lim": limit}
    extra = ""
    if contract_ids:
        extra = " AND c.contract_id = CAST(:cid_one AS uuid)"
        params["cid_one"] = str(contract_ids[0])
    sql = (
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) "
        "SELECT c.id, c.contract_id, (c.embedding <=> CAST(:q AS vector)) AS d "
        "FROM clauses c JOIN contracts ct ON ct.id = c.contract_id "
        "WHERE c.embedding IS NOT NULL "
        "AND (ct.company_id = CAST(:cid AS uuid) OR ct.company_id IS NULL)" + extra +
        " ORDER BY c.embedding <=> CAST(:q AS vector) LIMIT :lim"
    )
    rows = db.execute(text(sql), params).all()
    db.rollback()
    lines = [r[0] for r in rows]
    return {
        "plan_lines": lines[:60],
        "uses_hnsw_index": any("ix_clauses_embedding_hnsw" in ln for ln in lines),
        "seq_scan_on_clauses": any("Seq Scan on clauses" in ln or "Parallel Seq Scan on clauses" in ln
                                   for ln in lines),
        "limit": limit,
    }


def db_facts(owner_url: str, app_url: str, bench: Bench) -> dict:
    import psycopg2
    facts = {}
    conn = connect_owner(owner_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE tablename = 'clauses' AND indexname = 'ix_clauses_embedding_hnsw'")
            row = cur.fetchone()
            facts["hnsw_index"] = {"present": bool(row),
                                   "name": row[0] if row else None,
                                   "definition": row[1] if row else None}
            if row:
                cur.execute("SELECT pg_size_pretty(pg_relation_size('ix_clauses_embedding_hnsw'))")
                facts["hnsw_index"]["size"] = cur.fetchone()[0]
            cur.execute(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('clauses', 'contracts') ORDER BY relname")
            facts["rls"] = [
                {"table": r[0], "row_security": r[1], "force": r[2]} for r in cur.fetchall()]
            cur.execute("SELECT version_num FROM alembic_version")
            facts["alembic_version"] = cur.fetchone()[0]
    finally:
        conn.close()
    engine, Sess = make_session_factory(app_url)
    try:
        db = open_session(Sess, DEFAULT_COMPANY)
        cur = db.execute(
            __import__("sqlalchemy").text(
                "SELECT current_user, (SELECT rolsuper FROM pg_roles WHERE rolname = current_user), "
                "(SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user)"))
        row = cur.fetchone()
        facts["session_role"] = {"current_user": row[0], "superuser": row[1],
                                 "bypassrls": row[2]}
        c_clauses = db.execute(
            __import__("sqlalchemy").text("SELECT count(*) FROM clauses")).scalar()
        c_contracts = db.execute(
            __import__("sqlalchemy").text("SELECT count(*) FROM contracts")).scalar()
        db.rollback()
        facts["visible_as_clm_app_company_a"] = {
            "clauses": c_clauses, "contracts": c_contracts}
    finally:
        engine.dispose()
    return facts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-name", default=None)
    parser.add_argument("--keep-db", action="store_true")
    parser.add_argument("--drop-only", action="store_true")
    parser.add_argument("--resume-after", action="store_true")
    parser.add_argument("--pool", type=int, default=None)
    parser.add_argument("--ef-search", type=int, default=None)
    args = parser.parse_args()

    from app.core.config import settings

    owner_base = _plain(settings.sqlalchemy_database_uri)
    if not owner_base.startswith("postgresql://"):
        raise SystemExit("review2_retrieval_bench needs a PostgreSQL DATABASE_URL")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    db_name = guard_db_name(args.db_name or f"contracts_scale_{stamp}")
    owner_url = _with_db(owner_base, db_name)
    app_user = settings.APP_DATABASE_USER or "clm_app"
    app_password = settings.APP_DATABASE_PASSWORD or "clm_app_local"
    app_url = _with_db(owner_base, db_name, app_user, app_password)
    app_url_sa = app_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    owner_url_sa = owner_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    secrets = [owner_base, app_url, app_password]

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    bench = Bench(RESULTS_DIR / "retrieval_bench.log", secrets)
    if args.pool is not None:
        os.environ["RAG_VECTOR_POOL"] = str(args.pool)
    if args.ef_search is not None:
        os.environ["RAG_HNSW_EF_SEARCH"] = str(args.ef_search)

    bench.say("Part A: retrieval benchmark on disposable scale database")
    bench.say(f"generated_at: {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    bench.say(f"database: {db_name}")
    bench.say(f"app_role: {app_user} (RLS on); owner role used only to load data/alembic")
    bench.say("passwords: not written to this log")

    if args.drop_only:
        guard_db_name(db_name)
        drop_database(owner_base, db_name, bench)
        return 0

    before_path = RESULTS_DIR / "retrieval_before.json"
    after_path = RESULTS_DIR / "retrieval_after.json"
    keep = args.keep_db or args.resume_after
    started = time.perf_counter()
    try:
        if not args.resume_after:
            create_database(owner_base, db_name, bench)
            t_mig1 = run_alembic(owner_url, ["upgrade", "0027_rls_full_coverage"],
                                 secrets, bench, "upgrade to 0027 (pre-index)")
            corpus = load_corpus(owner_url, bench)

            # ---------- BEFORE ----------
            engine_app, SessApp = make_session_factory(app_url_sa)
            try:
                db_before = open_session(SessApp, DEFAULT_COMPANY)
                user = SimpleNamespace(id=BENCH_USER_ID, role="admin",
                                       company_id=DEFAULT_COMPANY)
                queries = [{"query_id": i + 1, "topic": t, "question": q}
                           for i, (t, q) in enumerate(QUERIES)]
                a_contract_ids = _contract_ids_for("A", COMPANY_A_CONTRACTS)
                b_contract_ids = _contract_ids_for("B", COMPANY_B_CONTRACTS)
                scoped_ids = [_contract_ids_for("A", SCOPED_CONTRACT_INDEX + 1)[-1]]
                bench.say("--- BEFORE: original full-scan retrieval (clm_app, RLS on) ---")
                unscoped_before = measure(
                    retrieve_before, db_before, user, queries, None, TOP_K,
                    bench, "before unscoped")
                scoped_before = measure(
                    retrieve_before, db_before, user, queries, scoped_ids, TOP_K,
                    bench, "before scoped (1 contract)")
                db_before.close()
            finally:
                engine_app.dispose()

            facts_before = db_facts(owner_url, app_url_sa, bench)
            before_payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "database": db_name,
                "corpus": corpus,
                "top_k": TOP_K,
                "queries": queries,
                "scoped_contract_index": SCOPED_CONTRACT_INDEX,
                "scoped_contract_ids": scoped_ids,
                "role": "clm_app, DB_TENANT_RLS=on, app.company_id=default company A",
                "method": (
                    "retrieve_before() = exact copy of the pre-change "
                    "retrieve_clauses (SELECT all readable clauses, Python BM25 + "
                    "dense_scores + RRF + diversity). Reference top-10 lists are "
                    "the `top` arrays of unscoped per_query."),
                "migration_to_0027_seconds": t_mig1,
                "db_facts_before": facts_before,
                "unscoped": unscoped_before,
                "scoped": scoped_before,
            }
            before_path.write_text(json.dumps(before_payload, indent=2), encoding="utf-8")
            bench.say(f"wrote {before_path.name}")

            # ---------- APPLY INDEX MIGRATION ----------
            bench.say("--- applying migration 0028_clause_embedding_hnsw (disposable DB only) ---")
            t_index_build = run_alembic(owner_url, ["upgrade", "head"], secrets,
                                        bench, "upgrade head (0028 HNSW build on 30k clauses)")
            corpus["index_build_seconds_on_30k_company_a"] = t_index_build
            # Refresh planner statistics after index creation.
            conn = connect_owner(owner_url)
            try:
                with conn.cursor() as cur:
                    cur.execute("ANALYZE clauses")
                    cur.execute("ANALYZE contracts")
                conn.commit()
            finally:
                conn.close()
            facts_after_db = db_facts(owner_url, app_url_sa, bench)
            bench.say(f"db facts after migration: {json.dumps(facts_after_db)}")
            precondition = {
                "created_database": True,
                "pre_index_version": facts_before.get("alembic_version"),
                "index_build_seconds": t_index_build,
                "pre_index_hnsw_present": facts_before.get("hnsw_index", {}).get("present"),
            }
        else:
            bench.say("--- RESUME AFTER: using existing kept scale database ---")
            guard_db_name(db_name)
            if not before_path.exists():
                raise SystemExit("retrieval_before.json is missing; run full benchmark first")
            before_payload = json.loads(before_path.read_text(encoding="utf-8"))
            scoped_ids = before_payload["scoped_contract_ids"]
            queries = before_payload["queries"]
            corpus = before_payload.get("corpus", {})
            facts_after_db = db_facts(owner_url, app_url_sa, bench)
            precondition = {"created_database": False, "resumed": True}

        # ---------- AFTER ----------
        from app.services.ai.rag import retrieve_clauses
        from app.services.ai.embeddings import encode

        engine_app, SessApp = make_session_factory(app_url_sa)
        try:
            db_after = open_session(SessApp, DEFAULT_COMPANY)
            user = SimpleNamespace(id=BENCH_USER_ID, role="admin",
                                   company_id=DEFAULT_COMPANY)
            bench.say("--- AFTER: SQL vector retrieval (clm_app, RLS on) ---")
            unscoped_after = measure(
                retrieve_clauses, db_after, user, queries, None, TOP_K,
                bench, "after unscoped")
            scoped_after = measure(
                retrieve_clauses, db_after, user, queries, scoped_ids, TOP_K,
                bench, "after scoped (1 contract)")

            a_ids = set(_contract_ids_for("A", COMPANY_A_CONTRACTS))
            b_ids = set(_contract_ids_for("B", COMPANY_B_CONTRACTS))

            # Company filtering checks.
            b_user = SimpleNamespace(id=BENCH_USER_ID, role="admin",
                                     company_id=COMPANY_B)
            db_b = open_session(SessApp, COMPANY_B)
            b_res = retrieve_clauses(db_b, b_user, queries[0]["question"], None, top_k=TOP_K)
            db_b.rollback()
            db_b.close()
            b_check = {
                "actor_company": "B",
                "returned": len(b_res),
                "k": TOP_K,
                "all_from_company_b": all(r["contract_id"] in b_ids for r in b_res),
                "company_a_leaks": sum(1 for r in b_res if r["contract_id"] in a_ids),
            }
            db_after.rollback()

            # Plan checks (as clm_app with RLS on).
            q_vec = encode([QUERIES[0][1]])[0]
            q_lit = _vec_literal(q_vec)

            def explain_with_session(company_id: str, contract_ids=None):
                dbx = open_session(SessApp, company_id)
                try:
                    return explain_vector(dbx, q_lit, company_id, contract_ids,
                                          POOL_DEFAULT)
                finally:
                    dbx.close()

            plans = {
                "company_a_unscoped": explain_with_session(DEFAULT_COMPANY),
                "company_a_scoped_one_contract": explain_with_session(DEFAULT_COMPANY, scoped_ids),
                "company_b_unscoped": explain_with_session(COMPANY_B),
            }
            db_after.close()
        finally:
            engine_app.dispose()

        # Company predicate check without RLS (owner role) to prove the SQL
        # company filter itself excludes other companies.
        engine_owner, SessOwner = make_session_factory(owner_url_sa)
        try:
            db_o = SessOwner()
            user_a = SimpleNamespace(id=BENCH_USER_ID, role="admin",
                                     company_id=DEFAULT_COMPANY)
            o_res = retrieve_clauses(db_o, user_a, QUERIES[0][1], None, top_k=TOP_K)
            db_o.rollback()
            owner_filter_check = {
                "actor_company": "A",
                "role": "owner (RLS bypassed)",
                "returned": len(o_res),
                "k": TOP_K,
                "all_from_company_a": all(r["contract_id"] in a_ids for r in o_res),
                "company_b_leaks": sum(1 for r in o_res if r["contract_id"] in b_ids),
            }
            db_o.close()
        finally:
            engine_owner.dispose()

        # Recall@10 against the exact reference lists from "before".
        ref_by_id = {q["query_id"]: q for q in before_payload["unscoped"]["per_query"]}
        planted_by_query = _marker_clause_ids()
        recalls = []
        per_query_recall = []
        for q in unscoped_after["per_query"]:
            ref_top = ref_by_id[q["query_id"]]["top"]
            ref_ids = [r["clause_id"] for r in ref_top[:TOP_K]]
            new_ids = [r["clause_id"] for r in q["top"][:TOP_K]]
            planted = set(planted_by_query[q["query_id"] - 1])
            denom = min(TOP_K, len(ref_ids)) or 1
            hits = len(set(ref_ids) & set(new_ids))
            recall = hits / denom
            recalls.append(recall)
            per_query_recall.append({
                "query_id": q["query_id"],
                "question": q["question"],
                "reference_count": len(ref_ids),
                "returned": len(new_ids),
                "hits_at_10": hits,
                "recall_at_10": round(recall, 4),
                "exact_order_match": ref_ids == new_ids,
                "planted_targets": 10,
                "reference_planted_hits": len(set(ref_ids) & planted),
                "new_planted_hits": len(set(new_ids) & planted),
                "hits_at_10_ids": [cid for cid in new_ids if cid in set(ref_ids)],
                "missed_reference_ids": [cid for cid in ref_ids if cid not in set(new_ids)],
            })
        mean_recall = statistics.fmean(recalls) if recalls else 0.0
        min_recall = min(recalls) if recalls else 0.0
        recall_block = {
            "definition": "mean over 20 queries of |new top-10 ∩ reference top-10| / min(10, len(reference))",
            "reference": "retrieval_before.json unscoped per_query[].top (exact full-scan hybrid retrieval)",
            "mean_recall_at_10": round(mean_recall, 4),
            "min_recall_at_10": round(min_recall, 4),
            "queries_with_full_recall": sum(1 for r in recalls if r >= 1.0),
            "queries_with_recall_ge_0_95": sum(1 for r in recalls if r >= 0.95),
            "exact_order_matches": sum(1 for q in per_query_recall if q["exact_order_match"]),
            "reference_queries_with_all_10_planted_targets": sum(
                1 for q in per_query_recall if q["reference_planted_hits"] == 10),
            "new_queries_with_all_10_planted_targets": sum(
                1 for q in per_query_recall if q["new_planted_hits"] == 10),
            "recall_below_0_95": mean_recall < 0.95,
            "per_query": per_query_recall,
        }
        bench.say(f"recall@10: mean={recall_block['mean_recall_at_10']} "
                  f"min={recall_block['min_recall_at_10']} "
                  f"full={recall_block['queries_with_full_recall']}/20 "
                  f"exact_order={recall_block['exact_order_matches']}/20 "
                  f"below_0.95={recall_block['recall_below_0_95']}")

        speedup_median = None
        if before_payload["unscoped"]["summary"]["median_ms"]:
            speedup_median = round(
                before_payload["unscoped"]["summary"]["median_ms"] /
                unscoped_after["summary"]["median_ms"], 2)
        scoped_speedup = None
        if before_payload["scoped"]["summary"]["median_ms"]:
            scoped_speedup = round(
                before_payload["scoped"]["summary"]["median_ms"] /
                scoped_after["summary"]["median_ms"], 2)
        bench.say(f"speed-up unscoped median: {speedup_median}x; "
                  f"scoped median: {scoped_speedup}x")

        after_payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "database": db_name,
            "corpus": corpus,
            "top_k": TOP_K,
            "role": "clm_app, DB_TENANT_RLS=on, app.company_id=default company A",
            "retrieval_settings": {
                "RAG_VECTOR_POOL": int(os.environ.get("RAG_VECTOR_POOL", "400")),
                "RAG_HNSW_EF_SEARCH": int(os.environ.get("RAG_HNSW_EF_SEARCH", "400")),
                "hnsw_iterative_scan": "strict_order",
                "hnsw_max_scan_tuples": 100000,
                "company_filter": (
                    "SQL WHERE (contracts.company_id = actor company OR "
                    "contracts.company_id IS NULL) in the same SELECT as ORDER BY "
                    "embedding <=> query LIMIT pool; HNSW filtered search uses "
                    "pgvector iterative scan (iterative_scan=strict_order) so "
                    "filtered queries keep returning k rows. RLS stays on."),
            },
            "precondition": precondition,
            "db_facts_after_migration": facts_after_db,
            "unscoped": unscoped_after,
            "scoped": scoped_after,
            "speedup_unscoped_median": speedup_median,
            "speedup_scoped_median": scoped_speedup,
            "recall": recall_block,
            "company_filter_checks": {
                "as_clm_app_company_b": b_check,
                "as_owner_company_a": owner_filter_check,
            },
            "explain_plans": plans,
        }
        after_path.write_text(json.dumps(after_payload, indent=2), encoding="utf-8")
        bench.say(f"wrote {after_path.name}")

        # ---------- REVERSIBILITY CHECK ----------
        bench.say("--- checking migration reversibility (downgrade 0027 -> upgrade head) ---")
        t_down = run_alembic(owner_url, ["downgrade", "0027_rls_full_coverage"], secrets,
                             bench, "downgrade to 0027")
        conn = connect_owner(owner_url)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM pg_indexes WHERE tablename='clauses' "
                    "AND indexname='ix_clauses_embedding_hnsw'")
                dropped = cur.fetchone() is None
        finally:
            conn.close()
        t_up = run_alembic(owner_url, ["upgrade", "head"], secrets, bench,
                           "upgrade head again (recreate index)")
        conn = connect_owner(owner_url)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM pg_indexes WHERE tablename='clauses' "
                    "AND indexname='ix_clauses_embedding_hnsw'")
                recreated = cur.fetchone() is not None
        finally:
            conn.close()
        bench.say(f"reversibility: dropped_on_downgrade={dropped} recreated_on_upgrade={recreated}")
        after_payload["reversibility"] = {
            "downgrade_seconds": t_down, "upgrade_seconds": t_up,
            "index_absent_after_downgrade": dropped,
            "index_present_after_upgrade": recreated,
        }
        after_path.write_text(json.dumps(after_payload, indent=2), encoding="utf-8")
    finally:
        if not keep:
            try:
                drop_database(owner_base, db_name, bench)
            except Exception as exc:  # noqa: BLE001
                bench.say(f"WARNING: could not drop {db_name}: {exc}")
        else:
            bench.say(f"kept disposable database {db_name} (--keep-db/--resume-after)")
        bench.say(f"total benchmark wall time: {round(time.perf_counter() - started, 1)}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
