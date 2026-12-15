"""project plan generated from approved documents, and the risk register

- project_plans: one per project — the generated draft (milestones with their
  deliverables, the epic/story tree, risks) until it is accepted, and the ids
  of everything accepting it created.
- risks: the project's risk register (RISK-001…), seeded by an accepted plan
  and maintained by hand.
- deliverables gain the milestone they are due with, a due date and the
  requirement keys they deliver (source="plan" rows; kept by AI regeneration).

Revision ID: 0038_project_plan
Revises: 0037_authored_specs
Create Date: 2026-11-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0038_project_plan"
down_revision: Union[str, None] = "0037_authored_specs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.create_table(
        "project_plans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="none"),
        sa.Column("instructions", sa.Text()),
        sa.Column("draft", sa.JSON()),
        sa.Column("source_revisions", sa.JSON()),
        sa.Column("error", sa.Text()),
        sa.Column("model", sa.String(128)),
        sa.Column("generated_at", sa.DateTime(timezone=True)),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("accepted_by", sa.String(320)),
        sa.Column("created", sa.JSON()),
        *_timestamps(),
    )
    op.create_table(
        "risks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(32), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("category", sa.String(32)),
        sa.Column("likelihood", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("impact", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("owner_member_id", sa.Integer(),
                  sa.ForeignKey("members.id", ondelete="SET NULL")),
        sa.Column("mitigation", sa.Text()),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("source", sa.String(16), nullable=False, server_default="manual"),
        sa.Column("requirement_keys", sa.JSON()),
        *_timestamps(),
        sa.UniqueConstraint("project_id", "key", name="uq_risk_project_key"),
    )
    op.create_index("ix_risk_project_id", "risks", ["project_id"])
    op.add_column("deliverables", sa.Column("milestone_id", sa.Integer()))
    op.create_foreign_key("fk_deliverable_milestone", "deliverables", "milestones",
                          ["milestone_id"], ["id"], ondelete="SET NULL")
    op.add_column("deliverables", sa.Column("due_date", sa.Date()))
    op.add_column("deliverables", sa.Column("requirement_keys", sa.JSON()))


def downgrade() -> None:
    op.drop_column("deliverables", "requirement_keys")
    op.drop_column("deliverables", "due_date")
    op.drop_constraint("fk_deliverable_milestone", "deliverables", type_="foreignkey")
    op.drop_column("deliverables", "milestone_id")
    op.drop_index("ix_risk_project_id", "risks")
    op.drop_table("risks")
    op.drop_table("project_plans")
