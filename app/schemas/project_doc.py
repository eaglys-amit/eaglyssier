"""Project brief and authored lifecycle documents."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class BriefOut(BaseModel):
    brief: str | None
    planned_start: date | None
    planned_end: date | None
    sprint_length_days: int
    planned_velocity: float | None


class BriefIn(BaseModel):
    """Partial: only the fields sent are changed."""
    brief: str | None = Field(default=None, max_length=50_000)
    planned_start: date | None = None
    planned_end: date | None = None
    sprint_length_days: int = Field(default=14, ge=5, le=42)
    planned_velocity: float | None = Field(default=None, gt=0, le=10_000)


class ProjectDocRevisionOut(BaseModel):
    version: int
    kind: str  # approval | ai_draft
    note: str | None
    created_by: str | None
    created_at: datetime


class ProjectDocOut(BaseModel):
    id: int
    kind: str
    title: str
    purpose: str
    depends_on: list[str]
    status: str  # draft | in_review | approved
    # False while the document is still exactly its template outline.
    has_content: bool
    # Approved, but the working copy has been edited since.
    unapproved_changes: bool
    approved_version: int | None
    approved_at: datetime | None
    approved_by: str | None
    rev: int
    gen_status: str
    gen_error: str | None
    gen_model: str | None
    generated_at: datetime | None
    edited_at: datetime | None
    updated_at: datetime
    # BRD/PRD/SRS: the spec its approved text is tracked as (after first approval).
    spec_id: int | None = None
    spec_extract_status: str | None = None


class ProjectDocDetail(ProjectDocOut):
    markdown: str
    revisions: list[ProjectDocRevisionOut]


class ProjectDocRevisionDetail(ProjectDocRevisionOut):
    markdown: str


class DocContentIn(BaseModel):
    markdown: str
    base_rev: int


class DocDraftIn(BaseModel):
    instructions: str | None = Field(default=None, max_length=4000)
    reference_file_ids: list[int] = []


class DocApproveIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)
