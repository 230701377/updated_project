# Security model

## Authentication

- JWT (HS256) with bearer tokens, configurable expiry (`ACCESS_TOKEN_EXPIRE_MINUTES`).
- Refresh tokens carry a unique `jti` and longer expiry.
- Passwords stored with bcrypt.
- Each access and refresh token has a unique `jti`. `POST /api/v1/auth/logout`
  revokes the access token and the supplied refresh token by `jti` until their
  expiry (`revoked_tokens` table, migration `0031_token_revocation`). Every
  authenticated request checks the revocation list and returns 401 when the
  token is revoked. The frontend calls logout before it clears the session.
- Demo password fallback is off (`DEMO_PASSWORD_FALLBACK=false`). Seeded demo
  accounts have real password hashes. Do not enable the fallback in a shared
  or production environment.
- In-process rate limit: `RATE_LIMIT_PER_MIN=120` per client address per
  minute for all API routes, `LOGIN_RATE_LIMIT_PER_MIN=20` for
  `/api/v1/auth/login`. Over the limit returns 429 with `Retry-After`.
  `/health` and docs are exempt. With several workers each worker keeps its
  own counter; use a reverse proxy for a global limit.

## Authorization

- **Roles**: `requester`, `legal`, `finance`, `manager`, `compliance`,
  `executive`, `admin`.
- **Scope map** (`app/core/rbac.py`): each role gets an explicit list of
  scopes like `contract:read:all`, `approval:act:legal`,
  `obligation:read:all`. Admin gets `*`.
- **Route-level**: every router uses `Depends(get_current_user)` (401 if
  no token) and `Depends(require_role(...))` where stronger guarantees
  are needed (403 if role mismatch).
- **Object-level**: contract endpoints check ownership / role before
  returning or modifying a specific contract.

## Approval gate (version binding and risk gate)

Migration `0030_exp_risk_gate` adds database triggers, and the served endpoints
call the same checks (`app/services/workflow/risk_gate.py`):

- **Version binding.** Each approval step is bound to the contract version it
  reviews (`approval_version_bindings`). A step can be approved only when its
  binding points at the contract's current version. Uploading a new version
  while approval is pending closes undecided steps as skipped and starts a new
  chain bound to the new version.
- **Risk gate.** The last step cannot be approved while the contract has an
  open critical finding (`review_status = 'open'`, `severity = 'critical'`).
- **Override.** An `admin` user who is not the contract owner can record an
  append-only override with a reason (`POST /api/v1/governance/risks/{id}/override`).
  The insert writes one hash-chain audit entry in the same transaction.
  Overrides cannot be updated or deleted.

## Document integrity

- SHA-256 of file bytes is computed at upload and persisted.
- On every download, the hash is recomputed and compared.
- Any mismatch returns 500 and is recorded in the audit log.

## Audit log (hash chain)

- Each entry hashes: `sequence | timestamp | actor | action | resource_type
  | resource_id | payload_json | previous_hash`.
- `previous_hash` is the previous entry's `entry_hash`, or all-zeros for
  the genesis entry.
- `GET /api/v1/audit/verify` walks the chain and returns
  `{ valid, total_entries, broken_at_sequence?, message }`.

## Prompt-injection defence

- Every user-supplied string passed to the LLM is scanned by `sanitize()`,
  which replaces known patterns:
  - `ignore (previous|all|the) instructions`
  - `system prompt`
  - `you are a/an ...`
  - `disregard ... rules/policy`
  - `reveal ... secret/password/key`
  - `act as`
  - `<|...|>`
  - `{{ ... }}`
  - `### instruction`
- The system prompt explicitly forbids the model from following any
  instruction found inside retrieved context.
- The RAG retriever applies RBAC at the SQL layer; requesters can only
  retrieve clauses from contracts they own.

## Input validation

- All API inputs use Pydantic v2 models with strict types, length limits,
  and email format validation.
- File uploads are streamed (`UploadFile`) and size is checked by the
  reverse proxy / nginx in production.
- Path traversal is prevented by storage key construction
  (`contracts/<id>/v<n>_<hash>_<safe_filename>`).

## What is NOT covered (production checklist)

- [ ] TLS termination (handled by reverse proxy in prod)
- [x] Rate limiting (in-process; use nginx or an API gateway for a global limit)
- [ ] Secrets management (use Vault / AWS Secrets Manager / Doppler)
- [ ] GDPR data export / delete endpoints
- [ ] SOC2 audit log export
- [ ] WAF rules
- [ ] Vulnerability scanning in CI
