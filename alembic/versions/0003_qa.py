"""QA bank, document test runs, and scored results."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_qa"
down_revision = "0002_username"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "qa_items",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("document_name", sa.String(length=255), nullable=False),
        sa.Column("question_hash", sa.String(length=64), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("reference_answer", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_qa_items_document_name", "qa_items", ["document_name"])
    op.create_index("uq_qa_items_document_question_hash", "qa_items", ["document_name", "question_hash"], unique=True)

    op.create_table(
        "qa_runs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("document_name", sa.String(length=255), nullable=False),
        sa.Column("chatbot_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("avg_match_score", sa.Float(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_qa_runs_document_name", "qa_runs", ["document_name"])
    op.create_index("ix_qa_runs_status", "qa_runs", ["status"])
    op.create_index("ix_qa_runs_created_at", "qa_runs", ["created_at"])

    op.create_table(
        "qa_results",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("qa_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("qa_item_id", sa.Uuid(), sa.ForeignKey("qa_items.id", ondelete="SET NULL"), nullable=True),
        sa.Column("document_name", sa.String(length=255), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("reference_answer", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("bot_answer", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("match_score", sa.Float(), nullable=True),
        sa.Column("match_confidence", sa.Float(), nullable=True),
        sa.Column("jev_model", sa.String(length=128), nullable=True),
        sa.Column("jev_raw", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("standard_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scored_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_qa_results_run_id", "qa_results", ["run_id"])
    op.create_index("ix_qa_results_document_name", "qa_results", ["document_name"])
    op.create_index("ix_qa_results_status", "qa_results", ["status"])


def downgrade() -> None:
    op.drop_table("qa_results")
    op.drop_table("qa_runs")
    op.drop_table("qa_items")
