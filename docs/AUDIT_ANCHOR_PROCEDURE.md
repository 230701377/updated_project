# Audit anchor procedure

Purpose: limit the risk that one person with database access rewrites the audit
history or the copy of the anchor inside the database. The audit log is a
hash chain, and the database also stores its own anchor row. Both live in the
same database. A signed copy kept outside the database is the only check that
survives a full rewrite of the chain and its database anchor.

## Parts and key custody

- **Chain key** (`AUDIT_HMAC_KEY`): keys the audit chain hashes. Held by the
  application/operator.
- **Anchor key** (`AUDIT_ANCHOR_KEY`): signs anchor files. Must be a different
  secret from the chain key. Held by the person or team that exports and
  verifies the anchor (for example, internal audit or an external auditor), not
  by the database administrator. Keep it in a password manager or secrets
  vault, never in the repository.
- **Key id** (`AUDIT_ANCHOR_KEY_ID`, default `anchor-1`): recorded in each
  anchor record so the verifier knows which key to use.

An administrator who holds both the anchor key and write access to the anchor
files and the database can still rewrite history. The procedure lowers that
risk only when the anchor key and the off-site file are held separately.

## Off-server signing with Ed25519 (recommended for the live chain)

HMAC signing needs the anchor secret wherever the export runs. If the export
runs on the database server, an administrator who holds that key can sign a
forged anchor file. Ed25519 removes that need:

- The **private key** stays with the separate person or team (internal audit
  or an external auditor). Generate it on a protected machine, never on the
  database server, and never store it in the repository or `.env`.
- The **public key** is shared with the application team and verifiers. It can
  verify anchor files but cannot sign them.
- The auditor runs the exporter from their own machine with read-only database
  access and their private key file, then stores the anchor file off-site.

Generate a key pair once (on the auditor's machine):

```
openssl genpkey -algorithm ed25519 -out anchor_private.pem
openssl pkey -in anchor_private.pem -pubout -out anchor_public.pem
```

Export from the auditor's machine (private key never copied to the server):

```
python scripts/export_signed_anchor.py --db-url "$READONLY_DB_URL" \
    --algorithm ed25519 --key-file anchor_private.pem --out-dir ./anchors
```

Verify with only the public key (no signing secret and no application code):

```
python scripts/verify_anchor_standalone.py --file anchors/audit_anchor_....jsonl \
    --public-key-file anchor_public.pem \
    --database-url "$READONLY_DB_URL"
```

Records keep the old HMAC format when no `signature_algorithm` field is
present, so existing anchor files still verify with `--key`.

## How often to export

- Export at least **once per day** (cron or Task Scheduler), and also before
  any maintenance that restores or rebuilds the database.
- Keep every exported file. Files are JSON lines and are never rewritten.

## Export

From `backend/`, with `AUDIT_ANCHOR_KEY` set in the environment:

```
.venv/Scripts/python.exe scripts/export_signed_anchor.py --out-dir ../external_anchors
```

The command reads the database (no writes) and writes one file named
`audit_anchor_<UTC timestamp>_seq<N>_n<count>.jsonl`. It contains the head
sequence, head entry hash, entry count, UTC timestamp, the current database
anchor values, and an HMAC-SHA256 signature. It refuses to write if the anchor
key is missing or equal to the chain key.

## Where to store the files

Store the folder on a **separate machine, cloud account or WORM/off-site
storage** that the database administrator cannot write to. Copy each file
there right after export. Do not store the only copy on the database host.

## Verification (no application code)

`scripts/verify_anchor_standalone.py` uses only the standard library (plus
`psycopg2` when comparing with the database). It does not import the
application.

```
# Check the file alone (signature, format, order)
.venv/Scripts/python.exe scripts/verify_anchor_standalone.py \
    --file ../external_anchors/audit_anchor_....jsonl --key "$AUDIT_ANCHOR_KEY"

# Check the file against the live database
.venv/Scripts/python.exe scripts/verify_anchor_standalone.py \
    --file ../external_anchors/audit_anchor_....jsonl --key "$AUDIT_ANCHOR_KEY" \
    --database-url postgresql://contracts:contracts@localhost:5432/contracts \
    --chain-key "$AUDIT_HMAC_KEY"
```

Exit code 0 means valid; 1 means invalid; 2 means it could not run.

What it checks against the database:

- the entry at the anchored sequence still exists and has the anchored hash
  (a rewritten history fails);
- the live chain is not shorter than the anchored count (a removed tail fails);
- a live chain that is longer is reported as valid but stale (normal: entries
  were appended after the last export);
- with `--chain-key`, every entry hash in the database is recomputed.

## What this protects against

- editing or deleting audit entries, inserting or reordering entries;
- truncating the tail of the audit log;
- replacing the database anchor only;
- replacing the whole chain and the database anchor consistently.

## What it does not protect against

- someone who holds the anchor key **and** can rewrite or delete the anchor
  files **and** can write the database (they can forge a new signed chain);
- someone who prevents exports from running at all (missing files are a
  process failure, not a cryptographic detection);
- compromise of the machine where verification runs.

## Evidence (local demo test, 2026-12-18)

`backend/scripts/anchor_tamper_test.py` exports an anchor from the disposable
`contracts_demo` database, tampers with it in two ways, and checks that the
standalone verifier catches both:

- clean anchor verifies as valid;
- deleting the last audit entry is caught: anchored entry 79 is missing and
  the count is 78 instead of 79;
- rewriting entry 2 and recomputing the chain is caught: the anchored hash at
  sequence 79 no longer matches.

Results: `results/task-f6-anchor/tamper_test.json` and `README.md`. The test
uses a fixed demo key and demo data only. The audit tamper matrix was also
re-run: `results/audit_tamper_matrix.json`.
