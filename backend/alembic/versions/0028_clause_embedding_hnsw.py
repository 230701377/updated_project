"""HNSW index on clauses.embedding for cosine vector search.

Revision ID: 0028_clause_embedding_hnsw
Revises: 0027_rls_full_coverage

Why this migration exists
-------------------------
``retrieve_clauses`` ranks clauses by cosine similarity. Without a vector
index the database scans every clause and sorts by distance; on 30,000 clauses
unscoped retrieval took about 18 seconds (results/task-3.2-scale/).

This migration creates an HNSW index with the operator class that matches the
``<=>`` cosine-distance operator used by the code: ``vector_cosine_ops``.
The table grants to ``clm_app`` already exist (migration 0026), and row-level
security is unchanged; an index does not change any policy.

Reversibility
-------------
Downgrade drops the index. The migration uses a normal CREATE INDEX (it takes
a SHARE lock on clauses, which blocks writes while the index builds). For a
busy live database, build it outside a transaction with
``CREATE INDEX CONCURRENTLY ix_clauses_embedding_hnsw ON clauses USING hnsw
(embedding vector_cosine_ops)`` instead, then stamp this revision.
"""
from alembic import op

revision = "0028_clause_embedding_hnsw"
down_revision = "0027_rls_full_coverage"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_clauses_embedding_hnsw"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON clauses "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
