"""Stage 3A PostgreSQL and pgvector persistence.

Revision ID: 001_stage3a
Revises: None
"""

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision = "001_stage3a"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "documents",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "document_type IN ('resume', 'job')", name="ck_documents_type"
        ),
        sa.CheckConstraint(
            "status IN ('active', 'deleted')", name="ck_documents_status"
        ),
    )
    op.create_index("ix_documents_owner_id", "documents", ["owner_id"])

    op.create_table(
        "document_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "document_id",
            sa.Text(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "is_current", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "document_id", "version_number", name="uq_document_versions_number"
        ),
        sa.UniqueConstraint(
            "document_id",
            "content_fingerprint",
            name="uq_document_versions_fingerprint",
        ),
        sa.CheckConstraint("version_number >= 1", name="ck_document_versions_number"),
        sa.CheckConstraint(
            "content_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_document_versions_fingerprint",
        ),
    )
    op.create_index(
        "ix_document_versions_document_id", "document_versions", ["document_id"]
    )
    op.create_index(
        "uq_document_versions_one_current",
        "document_versions",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("is_current = TRUE"),
    )

    op.create_table(
        "document_chunks",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("external_chunk_id", sa.Text(), nullable=False),
        sa.Column(
            "document_id",
            sa.Text(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_version_id",
            sa.Text(),
            sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("extracted_text", sa.Text(), nullable=False),
        sa.Column("estimated_token_count", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("section", sa.Text(), nullable=True),
        sa.Column("section_type", sa.Text(), nullable=True),
        sa.Column("filename", sa.Text(), nullable=True),
        sa.Column("source_block_type", sa.Text(), nullable=True),
        sa.Column("table_id", sa.Text(), nullable=True),
        sa.Column("table_row_index", sa.Integer(), nullable=True),
        sa.Column("table_header", sa.Text(), nullable=True),
        sa.Column("source_start_offset", sa.Integer(), nullable=False),
        sa.Column("source_end_offset", sa.Integer(), nullable=True),
        sa.Column("chunker_version", sa.Text(), nullable=False),
        sa.Column("counting_strategy", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "document_version_id",
            "external_chunk_id",
            name="uq_document_chunks_external",
        ),
        sa.UniqueConstraint(
            "document_version_id", "chunk_index", name="uq_document_chunks_index"
        ),
        sa.CheckConstraint("chunk_index >= 0", name="ck_document_chunks_index"),
        sa.CheckConstraint(
            "estimated_token_count >= 0", name="ck_document_chunks_tokens"
        ),
        sa.CheckConstraint("source_start_offset >= 0", name="ck_document_chunks_start"),
    )
    op.create_index(
        "ix_document_chunks_version",
        "document_chunks",
        ["document_version_id", "chunk_index"],
    )

    op.execute(
        """
        CREATE FUNCTION check_chunk_document_version() RETURNS trigger AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM document_versions dv
                WHERE dv.id = NEW.document_version_id
                  AND dv.document_id = NEW.document_id
            ) THEN
                RAISE EXCEPTION 'chunk document and document version do not match';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_document_chunks_document_version
        BEFORE INSERT OR UPDATE ON document_chunks
        FOR EACH ROW EXECUTE FUNCTION check_chunk_document_version()
        """
    )

    op.create_table(
        "embeddings",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "chunk_id",
            sa.Text(),
            sa.ForeignKey("document_chunks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_version_id",
            sa.Text(),
            sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("embedding_model_id", sa.Text(), nullable=False),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=False),
        sa.Column("vector", Vector(1024), nullable=False),
        sa.Column("preprocessing_version", sa.Text(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "chunk_id",
            "embedding_model_id",
            "preprocessing_version",
            name="uq_embeddings_compatible_config",
        ),
        sa.CheckConstraint(
            "embedding_dimensions = 1024", name="ck_embeddings_dimensions"
        ),
        sa.CheckConstraint("input_tokens >= 0", name="ck_embeddings_input_tokens"),
    )
    op.create_index(
        "ix_embeddings_version_model",
        "embeddings",
        ["document_version_id", "embedding_model_id"],
    )

    op.execute(
        """
        CREATE FUNCTION check_embedding_chunk_version() RETURNS trigger AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM document_chunks c
                WHERE c.id = NEW.chunk_id
                  AND c.document_version_id = NEW.document_version_id
            ) THEN
                RAISE EXCEPTION 'embedding chunk and document version do not match';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_embeddings_chunk_version
        BEFORE INSERT OR UPDATE ON embeddings
        FOR EACH ROW EXECUTE FUNCTION check_embedding_chunk_version()
        """
    )

    op.create_table(
        "embedding_operations",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "document_version_id",
            sa.Text(),
            sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("embedding_model_id", sa.Text(), nullable=False),
        sa.Column("preprocessing_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("expected_chunk_count", sa.Integer(), nullable=False),
        sa.Column(
            "persisted_chunk_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("failure_status", sa.Text(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_embedding_operations_status",
        ),
        sa.CheckConstraint(
            "expected_chunk_count >= 0", name="ck_embedding_operations_expected"
        ),
        sa.CheckConstraint(
            "persisted_chunk_count >= 0", name="ck_embedding_operations_persisted"
        ),
    )
    op.create_index(
        "ix_embedding_operations_version",
        "embedding_operations",
        ["document_version_id", "status"],
    )


def downgrade() -> None:
    op.drop_table("embedding_operations")
    op.execute("DROP TRIGGER IF EXISTS trg_embeddings_chunk_version ON embeddings")
    op.execute("DROP FUNCTION IF EXISTS check_embedding_chunk_version()")
    op.drop_table("embeddings")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_document_chunks_document_version ON document_chunks"
    )
    op.execute("DROP FUNCTION IF EXISTS check_chunk_document_version()")
    op.drop_table("document_chunks")
    op.drop_table("document_versions")
    op.drop_table("documents")
