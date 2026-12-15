"""Project plan generated from approved documents, and the risk register."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.breakdown import BreakdownNode


class PlanDeliverable(BaseModel):
    name: str
    description: str | None = None
    requirement_keys: list[str] = []


class PlanMilestone(BaseModel):
    key: str
    name: str
    goal: str | None = None
    deliverables: list[PlanDeliverable] = []


class PlanNode(BreakdownNode):
    # Top-level nodes only: the milestone key it belongs to (children inherit).
    milestone: str | None = None


class PlanRisk(BaseModel):
    title: str
    description: str | None = None
    category: str | None = None
    likelihood: int = Field(default=3, ge=1, le=5)
    impact: int = Field(default=3, ge=1, le=5)
    mitigation: str | None = None
    requirement_keys: list[str] = []


class PlanDraft(BaseModel):
    milestones: list[PlanMilestone]
    nodes: list[PlanNode]
    risks: list[PlanRisk] = []


class ScheduleSprint(BaseModel):
    index: int
    name: str
    start: date
    end: date
    points: float
    node_ids: list[str]
    milestones_due: list[str]


class ScheduleMilestone(BaseModel):
    key: str
    start: date
    target: date
    over_end: bool
    stories: int
    points: float


class PlanSettings(BaseModel):
    start: date
    start_assumed: bool
    end: date | None
    sprint_length_days: int
    velocity: float
    velocity_assumed: bool


class PlanSchedule(BaseModel):
    sprints: list[ScheduleSprint]
    milestones: list[ScheduleMilestone]
    node_sprint: dict[str, int]
    finish: date | None
    over_end: bool
    unestimated: int
    total_points: float


class RequirementRef(BaseModel):
    key: str
    title: str


class PlanCoverage(BaseModel):
    total: int
    covered: int
    uncovered: list[RequirementRef]


class PlanSourceDoc(BaseModel):
    kind: str
    title: str
    approved_version: int


class PushLogEntry(BaseModel):
    kind: str  # version | epic | story | sprint
    local_id: int
    name: str
    result: str  # created | existing | skipped | failed
    key: str | None = None
    note: str | None = None


class PlanOut(BaseModel):
    status: str  # none | running | ready | failed | accepted
    instructions: str | None
    error: str | None
    model: str | None
    generated_at: datetime | None
    accepted_at: datetime | None
    accepted_by: str | None
    # Why it can't be generated yet (no approved PRD/SRS), or None.
    gate_reason: str | None
    # The approved documents it would be (re)generated from right now.
    documents: list[PlanSourceDoc]
    # A document was approved again since this draft was generated.
    stale: bool
    deck: list[float]
    needs_breakdown: list[float]
    default_deck: bool
    settings: PlanSettings
    draft: PlanDraft | None
    schedule: PlanSchedule | None
    coverage: PlanCoverage | None
    created: dict | None
    # Push to Jira: why it can't run (no Jira / project_key), whether the board
    # is configured (sprints too), and the job's state and per-item log.
    push_blocker: str | None
    push_sprints: bool
    push_status: str  # none | running | done | partial | failed
    push_log: list[PushLogEntry]
    push_error: str | None
    pushed_at: datetime | None


class PlanGenerateIn(BaseModel):
    instructions: str | None = Field(default=None, max_length=4000)


class RiskOut(BaseModel):
    id: int
    key: str
    title: str
    description: str | None
    category: str | None
    likelihood: int
    impact: int
    score: int
    owner_member_id: int | None
    owner_name: str | None
    mitigation: str | None
    status: str
    source: str
    requirement_keys: list[str]
    updated_at: datetime


class RiskIn(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str | None = None
    category: str | None = None
    likelihood: int = Field(default=3, ge=1, le=5)
    impact: int = Field(default=3, ge=1, le=5)
    owner_member_id: int | None = None
    mitigation: str | None = None
    status: str = Field(default="open", pattern="^(open|mitigating|closed|accepted)$")


class RiskPatch(BaseModel):
    """Partial: only the fields sent are changed."""
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = None
    category: str | None = None
    likelihood: int | None = Field(default=None, ge=1, le=5)
    impact: int | None = Field(default=None, ge=1, le=5)
    owner_member_id: int | None = None
    mitigation: str | None = None
    status: str | None = Field(default=None, pattern="^(open|mitigating|closed|accepted)$")
