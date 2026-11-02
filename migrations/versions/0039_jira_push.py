"""push an accepted project plan to Jira

- project_plans gain the push job's state: status, a per-item log (what was
  created in Jira, skipped, or failed and why) and when it finished.
- milestones gain the id of the Jira version (release) created for them.

Created issues are recorded on the tasks' existing external_key and sprints on
their external_id, so a retried push skips what already exists and the next
sync adopts the rows instead of adding duplicates.

Revision ID: 0039_jira_push
Revises: 0038_project_plan
Create Date: 2026-11-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0039_jira_push"
down_revision: Union[str, None] = "0038_project_plan"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("project_plans", sa.Column("push_status", sa.String(16), nullable=False,
                                             server_default="none"))
    op.add_column("project_plans", sa.Column("push_log", sa.JSON()))
    op.add_column("project_plans", sa.Column("push_error", sa.Text()))
    op.add_column("project_plans", sa.Column("pushed_at", sa.DateTime(timezone=True)))
    op.add_column("milestones", sa.Column("external_version_id", sa.String(64)))


def downgrade() -> None:
    op.drop_column("milestones", "external_version_id")
    for col in ("pushed_at", "push_error", "push_log", "push_status"):
        op.drop_column("project_plans", col)
