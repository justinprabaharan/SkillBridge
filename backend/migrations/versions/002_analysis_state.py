"""Durable analyses and document revision counters.

Revision ID: 002_analysis_state
Revises: 001_stage3a
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "002_analysis_state"
down_revision = "001_stage3a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_revisions",
        sa.Column(
            "document_id",
            sa.Text(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("revision >= 0", name="ck_document_revisions_nonnegative"),
    )
    op.create_index(
        "ix_document_revisions_owner", "document_revisions", ["owner_id"]
    )

    op.create_table(
        "analyses",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column(
            "resume_id",
            sa.Text(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            sa.Text(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("resume_version_id", sa.Text(), nullable=False),
        sa.Column("resume_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("job_version_id", sa.Text(), nullable=False),
        sa.Column("job_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="1"),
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
        sa.UniqueConstraint(
            "owner_id", "resume_id", "job_id", name="uq_analyses_owner_documents"
        ),
        sa.CheckConstraint("revision >= 1", name="ck_analyses_revision"),
        sa.CheckConstraint("resume_revision >= 0", name="ck_analyses_resume_revision"),
        sa.CheckConstraint("job_revision >= 0", name="ck_analyses_job_revision"),
    )
    op.create_index("ix_analyses_owner", "analyses", ["owner_id"])
    op.create_index("ix_analyses_resume", "analyses", ["owner_id", "resume_id"])
    op.create_index("ix_analyses_job", "analyses", ["owner_id", "job_id"])

    # Documents uploaded before this migration still need a zero revision
    # counter so analyses remain writable after the upgrade.
    op.execute(
        """
        INSERT INTO document_revisions (document_id, owner_id, revision)
        SELECT id, owner_id, 0 FROM documents
        ON CONFLICT (document_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("analyses")
    op.drop_table("document_revisions")
