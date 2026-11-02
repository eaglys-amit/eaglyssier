"""specs extracted from approved project documents

Approving a BRD, PRD or SRS makes its approved text a tracked spec
(`source="authored"`), so its BR-/US-/PR-/FR-/NFR- requirements are traced to
the work like any other spec. Re-approving gives the spec its next version.
One spec per document; SET NULL keeps the spec and its links if the document
row ever goes.

Revision ID: 0037_authored_specs
Revises: 0036_project_docs
Create Date: 2026-11-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0037_authored_specs"
down_revision: Union[str, None] = "0036_project_docs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("specs", sa.Column("project_doc_id", sa.Integer()))
    op.create_foreign_key("fk_spec_project_doc", "specs", "project_docs",
                          ["project_doc_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint("uq_spec_project_doc", "specs", ["project_doc_id"])


def downgrade() -> None:
    op.drop_constraint("uq_spec_project_doc", "specs", type_="unique")
    op.drop_constraint("fk_spec_project_doc", "specs", type_="foreignkey")
    op.drop_column("specs", "project_doc_id")
