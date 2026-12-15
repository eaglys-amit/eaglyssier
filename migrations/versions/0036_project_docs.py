"""project brief and authored lifecycle documents

A new project starts from documents, not from a backlog: a brief, then BRD →
PRD → SRS → SDD (plus RFP and UAT plan), drafted by AI from the brief and the
documents before them, edited in the app, and approved.

- projects gain the brief and the planning window (start, end, sprint length,
  expected velocity) a generated plan is later scheduled into.
- project_docs: one row per document type per project; `markdown` is the
  working copy, `approved_revision_id` points at what downstream work uses.
- project_doc_revisions: immutable snapshots on approval and after AI drafts.

The circular reference (doc → its approved revision → doc) is created in two
steps, the docs → revisions foreign key added after both tables exist.

Revision ID: 0036_project_docs
Revises: 0035_requirement_checks
Create Date: 2026-11-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0036_project_docs"
down_revision: Union[str, None] = "0035_requirement_checks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
    ]


def upgrade() -> None:
    op.add_column("projects", sa.Column("brief", sa.Text()))
    op.add_column("projects", sa.Column("planned_start", sa.Date()))
    op.add_column("projects", sa.Column("planned_end", sa.Date()))
    op.add_column("projects", sa.Column("sprint_length_days", sa.Integer(), nullable=False,
                                        server_default="14"))
    op.add_column("projects", sa.Column("planned_velocity", sa.Float()))

    op.create_table(
        "project_docs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("markdown", sa.Text(), nullable=False, server_default=""),
        sa.Column("rev", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("approved_revision_id", sa.Integer()),
        sa.Column("gen_status", sa.String(16), nullable=False, server_default="none"),
        sa.Column("gen_error", sa.Text()),
        sa.Column("gen_model", sa.String(128)),
        sa.Column("generated_at", sa.DateTime(timezone=True)),
        sa.Column("edited_at", sa.DateTime(timezone=True)),
        *_timestamps(),
        sa.UniqueConstraint("project_id", "kind", name="uq_project_doc_kind"),
    )
    op.create_table(
        "project_doc_revisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("doc_id", sa.Integer(),
                  sa.ForeignKey("project_docs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("created_by", sa.String(320)),
        *_timestamps(),
        sa.UniqueConstraint("doc_id", "version", name="uq_project_doc_revision"),
    )
    op.create_foreign_key(
        "fk_project_doc_approved_revision", "project_docs", "project_doc_revisions",
        ["approved_revision_id"], ["id"], ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_project_doc_approved_revision", "project_docs", type_="foreignkey")
    op.drop_table("project_doc_revisions")
    op.drop_table("project_docs")
    for col in ("planned_velocity", "sprint_length_days", "planned_end", "planned_start", "brief"):
        op.drop_column("projects", col)
