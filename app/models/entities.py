"""Core domain models: projects, integrations, members, sprints, tasks, git, reports."""
from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class IntegrationType(str, enum.Enum):
    jira = "jira"
    github = "github"
    gitlab = "gitlab"
    slack = "slack"       # stubbed in iteration 1
    google = "google"     # stubbed in iteration 1


class StatusCategory(str, enum.Enum):
    todo = "todo"
    in_progress = "in_progress"
    done = "done"


class SyncStatus(str, enum.Enum):
    running = "running"
    success = "success"
    failed = "failed"


class ProjectRole(str, enum.Enum):
    """A member's role on one project; see app.api.authz for what each may do."""

    vp_product = "vp_product"
    tech_lead = "tech_lead"
    project_manager = "project_manager"
    developer = "developer"


class ReportStatus(str, enum.Enum):
    pending = "pending"
    generating = "generating"
    ready = "ready"
    failed = "failed"


class Project(Base, TimestampMixin):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    key: Mapped[str | None] = mapped_column(String(64), unique=True)  # short slug
    description: Mapped[str | None] = mapped_column(Text)
    # LLM provider used for per-commit code analysis (see app.services.analyzers).
    analysis_provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="claude_cli", server_default="claude_cli"
    )
    # Optional model override for the provider (e.g. "opus"/"sonnet"/"haiku" for
    # the Claude CLI). NULL/empty = provider default.
    analysis_model: Mapped[str | None] = mapped_column(String(64))
    # LLM-generated deliverables state (see app.services.deliverables).
    deliverables_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    deliverables_error: Mapped[str | None] = mapped_column(Text)
    deliverables_model: Mapped[str | None] = mapped_column(String(128))
    deliverables_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Persisted analysis scope for KPI/Evaluation generation (see app.services.scope):
    # {"member_ids": [], "sprint_ids": [], "repo_ids": [], "start_date": null, "end_date": null}
    analysis_scope: Mapped[dict | None] = mapped_column(JSON)
    # Generate an executive report every Monday covering the past week
    # (see app.scheduler.generate_weekly_exec_reports).
    exec_report_weekly: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Inception: the brief the lifecycle documents are drafted from, and the
    # planning window a generated plan is scheduled into (app.services.project_docs).
    brief: Mapped[str | None] = mapped_column(Text)
    planned_start: Mapped[date | None] = mapped_column(Date)
    planned_end: Mapped[date | None] = mapped_column(Date)
    sprint_length_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=14, server_default="14"
    )
    planned_velocity: Mapped[float | None] = mapped_column(Float)  # points per sprint

    integrations: Mapped[list["Integration"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    sprints: Mapped[list["Sprint"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    repos: Mapped[list["GitRepo"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    tasks: Mapped[list["Task"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    deliverables: Mapped[list["Deliverable"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    members: Mapped[list["ProjectMember"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    story_point_scale: Mapped[list["StoryPointScale"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class Integration(Base, TimestampMixin):
    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("project_id", "type", name="uq_integration_project_type"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    type: Mapped[IntegrationType] = mapped_column(Enum(IntegrationType), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(512))
    # Fernet-encrypted secret token/blob (see app.services.crypto)
    credentials_enc: Mapped[str | None] = mapped_column(Text)
    # Non-secret config: e.g. {"jira_project_key": "ABC", "board_id": 12} or {"repos": [...]}
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    project: Mapped["Project"] = relationship(back_populates="integrations")


class Member(Base, TimestampMixin):
    """A curated person, created by hand in the UI (never auto-created by sync)."""

    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    primary_email: Mapped[str | None] = mapped_column(String(320), index=True)

    # Project-scoped external accounts mapped to this member. member_id is
    # SET NULL on delete, so identities are unmapped (not deleted) when a member
    # is removed -> no cascade delete-orphan here.
    identities: Mapped[list["MemberIdentity"]] = relationship(back_populates="member")
    project_links: Mapped[list["ProjectMember"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )


class ProjectMember(Base, TimestampMixin):
    """Membership of a global Member in a project (selected in the project UI)."""

    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "member_id", name="uq_project_member"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"))

    # Per-member analysis data selection chosen on the Data tab (see
    # app.services.scope): {"sprint_ids": [], "repo_ids": [], "start_date":
    # null, "end_date": null}. KPI/Evaluation generation for this member reads it.
    analysis_scope: Mapped[dict | None] = mapped_column(JSON)

    # ProjectRole value; decides what the linked user may do in this project.
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ProjectRole.developer.value,
        server_default=ProjectRole.developer.value,
    )

    # LLM-generated KPI from this member's commits + Jira tasks (see app.services.kpi).
    kpi_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    kpi: Mapped[dict | None] = mapped_column(JSON)  # hard metrics + AI assessment
    kpi_error: Mapped[str | None] = mapped_column(Text)
    kpi_model: Mapped[str | None] = mapped_column(String(128))
    kpi_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship(back_populates="members")
    member: Mapped["Member"] = relationship(back_populates="project_links")


class User(Base, TimestampMixin):
    """A login. Linked to a curated Member, whose ProjectMember rows carry the
    per-project roles; `is_admin` is independent of those roles."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    member_id: Mapped[int | None] = mapped_column(
        ForeignKey("members.id", ondelete="SET NULL"), unique=True
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    member: Mapped["Member | None"] = relationship()


class UserSession(Base, TimestampMixin):
    """A server-side login session; the cookie holds the token, we store its hash."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    user: Mapped["User"] = relationship()


class EvaluationSheet(Base, TimestampMixin):
    """Per-project, per-member MBO FORM② evaluation sheet (see app.services.evaluation).

    `axes` maps each of the 6 axis keys (outcomes/value/cost/quality/delivery/
    ownership) to {planned_goal, key_results, self_eval, tech_lead_eval,
    final_eval} where grades are "S".."E" or None. `checklist` stores the
    normalized 16-item PASS/FAIL result of the HR FORM② checker prompt.
    """

    __tablename__ = "evaluation_sheets"
    __table_args__ = (
        UniqueConstraint("project_id", "member_id", name="uq_eval_project_member"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"))

    tech_lead_name: Mapped[str | None] = mapped_column(String(255))
    axes: Mapped[dict] = mapped_column(JSON, default=dict)
    evidence: Mapped[str | None] = mapped_column(Text)  # Evidence of Outcomes (URLs/refs)

    # One background LLM job at a time per sheet.
    job_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    job_kind: Mapped[str | None] = mapped_column(String(16))  # goals | results | checklist
    job_error: Mapped[str | None] = mapped_column(Text)
    job_model: Mapped[str | None] = mapped_column(String(128))
    goals_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    results_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checklist: Mapped[dict | None] = mapped_column(JSON)

    project: Mapped["Project"] = relationship()
    member: Mapped["Member"] = relationship()


class MemberIdentity(Base, TimestampMixin):
    """A project-scoped external account (jira/github/gitlab) discovered in sync.

    One row per external account seen in a project's synced data. `member_id` is
    the curated Member it's mapped to, or NULL when discovered-but-unmapped.
    Synced rows (task assignee, commit/PR author, review reviewer) reference this
    identity, so mapping/remapping an account re-attributes all history via the join.
    """

    __tablename__ = "member_identities"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "system", "external_id", name="uq_identity_project_system_external"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id", ondelete="SET NULL"))
    system: Mapped[IntegrationType] = mapped_column(Enum(IntegrationType), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320), index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))

    project: Mapped["Project"] = relationship()
    member: Mapped["Member"] = relationship(back_populates="identities")


class Sprint(Base, TimestampMixin):
    __tablename__ = "sprints"
    __table_args__ = (
        UniqueConstraint("project_id", "external_id", name="uq_sprint_project_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    # NULL for locally-created sprints. Postgres treats NULLs as distinct in a
    # UNIQUE constraint, so any number of local sprints coexist and the
    # constraint above keeps deduplicating synced ones.
    external_id: Mapped[str | None] = mapped_column(String(64))
    # 'sync'  = owned by a connector; _upsert_sprint may overwrite it.
    # 'local' = created in the Scrums tab; sync must never touch it.
    # The Python default is 'local' so an insert that forgets to set it can
    # never be clobbered by a sync; server_default backfills existing rows.
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="local", server_default="sync"
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str | None] = mapped_column(String(32))  # active/closed/future
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    complete_date: Mapped[date | None] = mapped_column(Date)
    goal: Mapped[str | None] = mapped_column(Text)
    # Manual capacity-days override for focus-factor allocation (see
    # app.services.capacity). NULL = fall back to business days between
    # start_date/end_date.
    working_days: Mapped[int | None] = mapped_column(Integer)
    # Story points committed when the sprint started, stamped by
    # POST /sprints/{id}/start. NULL = derive the burndown baseline from the
    # first snapshot instead.
    committed_points: Mapped[float | None] = mapped_column(Float)

    project: Mapped["Project"] = relationship(back_populates="sprints")
    tasks: Mapped[list["Task"]] = relationship(back_populates="sprint")
    member_capacities: Mapped[list["SprintMemberCapacity"]] = relationship(
        back_populates="sprint", cascade="all, delete-orphan"
    )
    snapshots: Mapped[list["SprintSnapshot"]] = relationship(
        back_populates="sprint", cascade="all, delete-orphan"
    )


class SprintMemberCapacity(Base, TimestampMixin):
    """A member's focus factor for one sprint (see app.services.capacity).

    Allocated story points = focus_factor * the sprint's working days (1 day =
    1 point). Keyed on the global Member id, matching how KPI/scope reference
    members.
    """

    __tablename__ = "sprint_member_capacity"
    __table_args__ = (
        UniqueConstraint("sprint_id", "member_id", name="uq_sprint_member_capacity"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sprint_id: Mapped[int] = mapped_column(ForeignKey("sprints.id", ondelete="CASCADE"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"))
    focus_factor: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    sprint: Mapped["Sprint"] = relationship(back_populates="member_capacities")
    member: Mapped["Member"] = relationship()


class Milestone(Base, TimestampMixin):
    """A dated goal above the sprint horizon — a release, a launch, a gate.

    Owns no numbers of its own. Progress is a leaf-only story-point rollup of
    the tasks pointing at it (Task.milestone_id), and the sprints a milestone
    spans are *derived* from those tasks rather than stored — so moving a task
    between sprints on the board keeps the roadmap honest without a second
    write. See app.services.milestones.

    No `source` column, unlike Sprint/Task: no connector owns milestones, they
    are always created here, and so sync_scoped() does not apply.
    """

    __tablename__ = "milestones"
    __table_args__ = (Index("ix_milestone_project_id", "project_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # The roadmap bar's left edge. NULL falls back to the earliest linked
    # sprint's start, so a bar always has somewhere to begin.
    start_date: Mapped[date | None] = mapped_column(Date)
    # The date the forecast is judged against, and the diamond on the bar.
    target_date: Mapped[date | None] = mapped_column(Date)
    # planned | in_progress | released | cancelled. Set by hand; distinct from
    # the derived `health`, which the service computes from points and velocity.
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="planned", server_default="planned"
    )
    released_date: Mapped[date | None] = mapped_column(Date)
    # Roadmap row order, sparse like Task.rank (see tasks_svc.RANK_STEP).
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # The Jira version (release) created for it by a plan push; tasks pushed
    # with it carry it as their fixVersion.
    external_version_id: Mapped[str | None] = mapped_column(String(64))

    project: Mapped["Project"] = relationship()
    tasks: Mapped[list["Task"]] = relationship(back_populates="milestone")


class Task(Base, TimestampMixin):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "external_key", name="uq_task_project_key"),
        Index("ix_task_parent_id", "parent_id"),
        Index("ix_task_milestone_id", "milestone_id"),
        Index("ix_task_project_sprint_rank", "project_id", "sprint_id", "rank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    sprint_id: Mapped[int | None] = mapped_column(ForeignKey("sprints.id", ondelete="SET NULL"))
    # The milestone this work counts toward. SET NULL like sprint_id: deleting
    # a milestone releases its tasks rather than destroying them.
    #
    # _upsert_task in app.services.sync assigns an explicit field list that
    # does not include this column, so a Jira re-sync preserves the link on a
    # source='sync' task. Keep it that way.
    milestone_id: Mapped[int | None] = mapped_column(
        ForeignKey("milestones.id", ondelete="SET NULL")
    )
    assignee_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("member_identities.id", ondelete="SET NULL")
    )
    # NULL for locally-created tasks — see the note on Sprint.external_id.
    external_key: Mapped[str | None] = mapped_column(String(64))  # e.g. ABC-123
    # 'sync' | 'local'. See Sprint.source; the same rules apply, and
    # app.services.tasks.sync_scoped is the shared guard.
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="local", server_default="sync"
    )
    # Breakdown tree parent (epic -> task -> subtask). SET NULL rather than
    # CASCADE: deleting a container promotes its children to top level instead
    # of silently destroying work, matching sprint_id/assignee_identity_id.
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    # Sparse manual ordering for the backlog board (step 1000, renumbered on
    # collision). Ranking is per project; filtering by sprint_id and then
    # ordering by rank also gives the correct within-sprint order.
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    priority: Mapped[str | None] = mapped_column(String(16))  # highest|high|medium|low|lowest
    acceptance_criteria: Mapped[str | None] = mapped_column(Text)
    issue_type: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(64))
    status_category: Mapped[StatusCategory] = mapped_column(
        Enum(StatusCategory), default=StatusCategory.todo
    )
    story_points: Mapped[float | None] = mapped_column(Float)
    # Where story_points came from. NULL for connector-synced estimates.
    #   ai     = proposed by an AI breakdown, not yet agreed by the team
    #   poker  = agreed in a planning-poker round
    #   manual = typed in by a person
    # Poker uses this to offer "re-estimate the AI's proposals" as its own
    # scope: without it, a proposed number is indistinguishable from a settled
    # one and the room never gets to challenge the model.
    estimate_source: Mapped[str | None] = mapped_column(String(16))
    worklog_seconds: Mapped[int] = mapped_column(Integer, default=0)  # working-hours source
    reopened_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at_src: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at_src: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at_src: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # first -> in progress
    resolved_at_src: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship(back_populates="tasks")
    sprint: Mapped["Sprint"] = relationship(back_populates="tasks")
    milestone: Mapped["Milestone | None"] = relationship(back_populates="tasks")
    assignee: Mapped["MemberIdentity"] = relationship()
    parent: Mapped["Task | None"] = relationship(
        back_populates="children", remote_side="Task.id"
    )
    children: Mapped[list["Task"]] = relationship(back_populates="parent")


class GitRepo(Base, TimestampMixin):
    __tablename__ = "git_repos"
    __table_args__ = (
        UniqueConstraint("project_id", "provider", "external_id", name="uq_repo_provider_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    provider: Mapped[IntegrationType] = mapped_column(Enum(IntegrationType), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    url: Mapped[str | None] = mapped_column(String(512))

    # Per-repo git data sync state (see app.services.sync.sync_repo).
    sync_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="idle", server_default="idle"
    )  # idle | running | done | failed
    sync_error: Mapped[str | None] = mapped_column(Text)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # LLM-generated repository overview (see app.services.repo_summary).
    summary_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    summary: Mapped[dict | None] = mapped_column(JSON)
    summary_error: Mapped[str | None] = mapped_column(Text)
    summary_model: Mapped[str | None] = mapped_column(String(128))
    summarized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # AI documentation set (see app.services.repo_docs / repo_doc_gen).
    #
    # NULL means the built-in template has never been seeded. An explicit marker
    # rather than inferring it from "no rows carry a template_key", because that
    # inference would resurrect a template document the user deliberately
    # deleted on the next visit to the page.
    docs_seeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # The model's proposal for extra folders/documents fitting this repo, staged
    # for review. Columns on the repo rather than a table of their own for the
    # reason the summary_* quintet above is shaped this way: only one proposal is
    # ever meaningful at a time, and its history has no value once accepted or
    # dismissed. A table would buy a list endpoint nobody wants.
    doc_suggest_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    doc_suggestions: Mapped[dict | None] = mapped_column(JSON)
    doc_suggest_error: Mapped[str | None] = mapped_column(Text)
    doc_suggest_model: Mapped[str | None] = mapped_column(String(128))
    doc_suggested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Spec-kit feature folders read from the repo (see app.services.repo_specs).
    # Off until someone connects it on the Specs tab; then every repo sync also
    # re-reads `spec_path` on the default branch.
    spec_sync_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    spec_path: Mapped[str] = mapped_column(
        String(512), nullable=False, default="specs/", server_default="specs/"
    )
    default_branch: Mapped[str | None] = mapped_column(String(255))
    spec_sync_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    spec_sync_error: Mapped[str | None] = mapped_column(Text)
    spec_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship(back_populates="repos")
    commits: Mapped[list["Commit"]] = relationship(
        back_populates="repo", cascade="all, delete-orphan"
    )
    pull_requests: Mapped[list["PullRequest"]] = relationship(
        back_populates="repo", cascade="all, delete-orphan"
    )


class Commit(Base, TimestampMixin):
    __tablename__ = "commits"
    __table_args__ = (UniqueConstraint("repo_id", "sha", name="uq_commit_repo_sha"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("git_repos.id", ondelete="CASCADE"))
    author_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("member_identities.id", ondelete="SET NULL")
    )
    sha: Mapped[str] = mapped_column(String(64), nullable=False)
    authored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    files_changed: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text)
    # 2+ parents (PR merge / branch update) — excluded from KPI/Evaluation metrics.
    is_merge: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # LLM code analysis of this commit's diff (see app.services.commit_analysis).
    analysis_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    analysis: Mapped[dict | None] = mapped_column(JSON)  # parsed structured result
    analysis_error: Mapped[str | None] = mapped_column(Text)
    analysis_model: Mapped[str | None] = mapped_column(String(128))
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # LLM attribution of this commit to a Jira task, scoped to the sprint that
    # contains authored_at and matched against task titles/descriptions (see
    # app.services.commit_link). linked_task_id NULL after a 'ready' run means
    # "no matching task in that sprint".
    linked_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL")
    )
    link_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    link_error: Mapped[str | None] = mapped_column(Text)
    link_reason: Mapped[str | None] = mapped_column(Text)  # LLM rationale for the match

    repo: Mapped["GitRepo"] = relationship(back_populates="commits")
    author: Mapped["MemberIdentity"] = relationship()
    linked_task: Mapped["Task"] = relationship()


class PullRequest(Base, TimestampMixin):
    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint("repo_id", "external_id", name="uq_pr_repo_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("git_repos.id", ondelete="CASCADE"))
    author_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("member_identities.id", ondelete="SET NULL")
    )
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)  # PR/MR number
    title: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(String(32))  # open/merged/closed
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    changed_files: Mapped[int] = mapped_column(Integer, default=0)
    created_at_src: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    merged_at_src: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    repo: Mapped["GitRepo"] = relationship(back_populates="pull_requests")
    author: Mapped["MemberIdentity"] = relationship()
    reviews: Mapped[list["PRReview"]] = relationship(
        back_populates="pull_request", cascade="all, delete-orphan"
    )


class PRReview(Base, TimestampMixin):
    __tablename__ = "pr_reviews"
    __table_args__ = (
        UniqueConstraint("pr_id", "external_id", name="uq_review_pr_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    pr_id: Mapped[int] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"))
    reviewer_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("member_identities.id", ondelete="SET NULL")
    )
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str | None] = mapped_column(String(32))  # approved/changes_requested/commented
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    pull_request: Mapped["PullRequest"] = relationship(back_populates="reviews")
    reviewer: Mapped["MemberIdentity"] = relationship()


class Deliverable(Base, TimestampMixin):
    __tablename__ = "deliverables"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    sprint_id: Mapped[int | None] = mapped_column(ForeignKey("sprints.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="done")
    linked_task_keys: Mapped[list] = mapped_column(JSON, default=list)
    # "ai" = LLM-generated (replaced on regenerate); "manual" = hand/seed-created (kept);
    # "plan" = promised by an accepted project plan (kept; status "planned" until done).
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )
    # source="plan": the milestone it is due with, and the requirements it delivers.
    milestone_id: Mapped[int | None] = mapped_column(
        ForeignKey("milestones.id", ondelete="SET NULL")
    )
    due_date: Mapped[date | None] = mapped_column(Date)
    requirement_keys: Mapped[list | None] = mapped_column(JSON)

    project: Mapped["Project"] = relationship(back_populates="deliverables")
    sprint: Mapped["Sprint"] = relationship()
    milestone: Mapped["Milestone | None"] = relationship()


class Report(Base, TimestampMixin):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    report_type: Mapped[str] = mapped_column(String(32), default="sprint")  # sprint|project
    scope: Mapped[dict] = mapped_column(JSON, default=dict)  # {"sprint_id": 1} or date range
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[ReportStatus] = mapped_column(Enum(ReportStatus), default=ReportStatus.pending)
    html_key: Mapped[str | None] = mapped_column(String(512))  # RustFS object key
    pdf_key: Mapped[str | None] = mapped_column(String(512))
    error: Mapped[str | None] = mapped_column(Text)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship()


class StoryPointScale(Base, TimestampMixin):
    """Per-project story-point reference scale (points -> time band + risk).

    Used as estimation guidance and to flag tasks whose logged hours fall
    outside the band for their points.
    """

    __tablename__ = "story_point_scale"
    __table_args__ = (
        UniqueConstraint("project_id", "points", name="uq_scale_project_points"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    points: Mapped[int] = mapped_column(Integer, nullable=False)
    min_hours: Mapped[float | None] = mapped_column(Float)
    max_hours: Mapped[float | None] = mapped_column(Float)
    risk: Mapped[str] = mapped_column(String(32), default="None")
    needs_breakdown: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(String(255))

    project: Mapped["Project"] = relationship(back_populates="story_point_scale")


class SyncRun(Base, TimestampMixin):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    integration_id: Mapped[int] = mapped_column(
        ForeignKey("integrations.id", ondelete="CASCADE")
    )
    status: Mapped[SyncStatus] = mapped_column(Enum(SyncStatus), default=SyncStatus.running)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)

    integration: Mapped["Integration"] = relationship()


class PokerSession(Base, TimestampMixin):
    """A planning-poker session: an ordered set of tasks to estimate together.

    DB-backed with 2s frontend polling rather than websockets — this app has no
    broadcast layer, and a poker round changes state a handful of times per
    minute. Participants self-identify by picking a Member, because there is no
    auth; votes are therefore advisory, which is fine for a team in a room.
    """

    __tablename__ = "poker_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    # SET NULL: a session may outlive the sprint it was planning for.
    sprint_id: Mapped[int | None] = mapped_column(ForeignKey("sprints.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="open", server_default="open"
    )  # open | closed
    # Whoever started the session. Only they may reveal, so one early click
    # can't turn the cards over while the room is still thinking. SET NULL so a
    # deleted member doesn't leave a session nobody can ever reveal — it falls
    # back to open reveal instead.
    facilitator_member_id: Mapped[int | None] = mapped_column(
        ForeignKey("members.id", ondelete="SET NULL")
    )
    # The task currently on the table. Explicit rather than "whatever is first
    # in the queue": the room decides what it estimates next, so finishing one
    # task doesn't drag an unrelated one in front of people who were still
    # talking. NULL means nothing is selected — the queue is waiting on the
    # facilitator, which is a legitimate resting state, not an error.
    #
    # A task, not a round, so a re-vote keeps the same task on the table. Stale
    # values are harmless: build_detail only honours it while that task's newest
    # round is still unsettled.
    active_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL")
    )
    # Deck snapshotted from StoryPointScale at creation, so editing the project
    # scale mid-session can't change the cards under the players.
    deck: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Values the scale flagged needs_breakdown when the deck was taken.
    breakdown_points: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship()
    sprint: Mapped["Sprint"] = relationship()
    facilitator: Mapped["Member"] = relationship()
    rounds: Mapped[list["PokerRound"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class PokerRound(Base, TimestampMixin):
    """One task's estimation round. `attempt` allows a re-vote after discussion."""

    __tablename__ = "poker_rounds"
    __table_args__ = (
        UniqueConstraint("session_id", "task_id", "attempt", name="uq_poker_round_task_attempt"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("poker_sessions.id", ondelete="CASCADE")
    )
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    # Queue order within the session, and therefore which task the room votes on
    # next — `build_detail` takes the first unsettled round in this order. Every
    # attempt of a task carries the same rank, so a re-vote keeps the slot the
    # queue was dragged to. Server-owned: clients move positionally
    # ("after task N") and never send a rank, exactly like Task.rank.
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # voting   -> vote values are withheld from the API payload
    # revealed -> values visible; applied -> written to Task.story_points
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="voting", server_default="voting"
    )  # voting | revealed | applied | skipped
    final_points: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text)  # what the discussion settled
    revealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    session: Mapped["PokerSession"] = relationship(back_populates="rounds")
    task: Mapped["Task"] = relationship()
    votes: Mapped[list["PokerVote"]] = relationship(
        back_populates="round", cascade="all, delete-orphan"
    )


class PokerVote(Base, TimestampMixin):
    """One member's card for one round.

    Upserted on (round, member): changing your mind before the reveal replaces
    the card rather than adding a second one.
    """

    __tablename__ = "poker_votes"
    __table_args__ = (
        UniqueConstraint("round_id", "member_id", name="uq_poker_vote_round_member"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("poker_rounds.id", ondelete="CASCADE"))
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"))
    points: Mapped[float | None] = mapped_column(Float)  # NULL when abstaining
    # The "?" card: I don't know enough to estimate this. Distinct from not
    # having voted, and it must not drag the consensus toward zero.
    abstain: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    round: Mapped["PokerRound"] = relationship(back_populates="votes")
    member: Mapped["Member"] = relationship()


class ReferenceFolder(Base, TimestampMixin):
    """A folder in the project's reference document tree.

    An adjacency list, like Task.parent_id: one self-FK gives arbitrary depth
    with no closure table to keep in sync. Document trees here are a handful of
    levels at most, so the whole set is read in one query and assembled in
    Python rather than with a recursive CTE.

    The two delete rules differ on purpose. ``parent_id`` CASCADEs, so deleting
    a folder takes its subfolders with it — an empty shell of child folders
    would be worse than nothing. But ``ReferenceFile.folder_id`` is SET NULL, so
    the documents themselves survive at the project root: filing is
    organizational, and losing a spec because someone tidied up would be
    unrecoverable once the blob is gone. Re-filing a document is merely a
    nuisance.

    Sibling names are kept unique case-insensitively by
    app.services.references.  Not a UniqueConstraint, because Postgres treats
    NULLs as distinct and every top-level folder has parent_id IS NULL, so the
    constraint would silently not apply exactly where it is needed most.
    """

    __tablename__ = "reference_folders"
    __table_args__ = (
        Index("ix_reference_folder_project_id", "project_id"),
        Index("ix_reference_folder_parent_id", "parent_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    # NULL = a top-level folder, directly under the project root.
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("reference_folders.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    project: Mapped["Project"] = relationship()


class ReferenceFile(Base, TimestampMixin):
    """An uploaded reference document (md/txt/html/pdf) stored in RustFS.

    Feeds AI task breakdown: ``extracted_text`` is the plain text handed to the
    model, so the bytes only ever need to come back for a human download. They
    live in object storage under ``references/{project_id}/{id}/{filename}``,
    mirroring how report artifacts are keyed.
    """

    __tablename__ = "reference_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    # Optional attachment point. SET NULL so deleting a task keeps the document —
    # a spec usually outlives whichever ticket first referenced it.
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    # Where the document is filed. NULL = the project root, which is also what
    # every document uploaded before folders existed keeps. SET NULL for the
    # reason spelled out on ReferenceFolder: tidying up must not destroy bytes.
    folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("reference_folders.id", ondelete="SET NULL"), index=True
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # md | txt | html | pdf
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    extracted_text: Mapped[str | None] = mapped_column(Text)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Extraction runs inline on upload (fast enough under the size cap), but the
    # status columns still exist so the UI can show "no text extractable" and
    # offer a retry — the observability of a job without the polling latency.
    extract_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    extract_error: Mapped[str | None] = mapped_column(Text)

    project: Mapped["Project"] = relationship()
    task: Mapped["Task"] = relationship()
    folder: Mapped["ReferenceFolder"] = relationship()


class RepoDocFolder(Base, TimestampMixin):
    """A folder in one repository's AI documentation set.

    The same adjacency list as :class:`ReferenceFolder`, and CASCADEs on
    ``parent_id`` for the same reason: deleting a folder takes its subfolders,
    because an empty shell of child folders is worse than nothing.

    ``template_key`` — not ``name`` — is what makes seeding idempotent. Renaming
    ``01_Requirements_&_Design`` must not cause the next seed to create a second
    copy of it, so the stable slug is the identity and the name is free text.

    Sibling names are kept unique case-insensitively by
    app.services.repo_docs, not by a UniqueConstraint, for the reason spelled
    out on ReferenceFolder: Postgres treats NULLs as distinct and every
    top-level folder has ``parent_id IS NULL``, so the constraint would silently
    not apply exactly where duplicates are most likely.
    """

    __tablename__ = "repo_doc_folders"
    __table_args__ = (
        # NULL template_keys stay distinct in Postgres, so any number of manual
        # and AI-suggested folders coexist under this constraint.
        UniqueConstraint("repo_id", "template_key", name="uq_repo_doc_folder_template"),
        Index("ix_repo_doc_folder_repo_id", "repo_id"),
        Index("ix_repo_doc_folder_parent_id", "parent_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("git_repos.id", ondelete="CASCADE"))
    # NULL = a top-level folder, directly under the set root.
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("repo_doc_folders.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # The template's 01_..04_ prefixes only order the built-in folders; AI and
    # manual ones carry no prefix and would interleave arbitrarily by name.
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )  # template | ai | manual
    template_key: Mapped[str | None] = mapped_column(String(64))

    repo: Mapped["GitRepo"] = relationship()


class RepoDoc(Base, TimestampMixin):
    """One markdown document in a repository's documentation set.

    The bytes live in RustFS under
    ``repo-docs/{repo_id}/{doc_id}/{safe_filename(title)}.md``, mirroring how
    reference documents and report artifacts are keyed. The key is computed at
    the first write and then never rewritten — not even on rename.
    ``storage_key`` is the truth and the path is only a debugging hint; renaming
    the object would mean a put + delete pair with a window in which a crash
    loses the only copy, to make a path prettier that nothing reads.

    ``folder_id`` is SET NULL where :attr:`RepoDocFolder.parent_id` CASCADEs,
    the same split ReferenceFile draws and for the same reason: filing is
    organizational, the blob is the only copy, and losing a generated document
    because someone tidied up folders would be unrecoverable. Documents survive
    at the set root.

    ``storage_key`` is nullable here where ReferenceFile's is not: the template
    seeds eleven documents *before* any of them has been generated, so a row
    legitimately exists with nothing behind it.
    """

    __tablename__ = "repo_docs"
    __table_args__ = (
        UniqueConstraint("repo_id", "template_key", name="uq_repo_doc_template"),
        Index("ix_repo_doc_repo_id", "repo_id"),
        Index("ix_repo_doc_folder_id", "folder_id"),
        # The drain worker's queue probe and the UI's queue counters both filter
        # on exactly this pair.
        Index("ix_repo_doc_repo_status", "repo_id", "status"),
        Index("ix_repo_doc_repo_rank", "repo_id", "rank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("git_repos.id", ondelete="CASCADE"))
    # NULL = filed at the root of the set.
    folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("repo_doc_folders.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    # Repo-scoped, not folder-scoped: the drain worker orders the queue by
    # (rank, id) with no join to folders, and moving a document between folders
    # then needs no re-rank.
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )  # template | ai | manual
    template_key: Mapped[str | None] = mapped_column(String(64))

    # What this document must contain, and which diagrams belong in it. Seeded
    # from the built-in template, supplied by the model for AI-suggested
    # documents, editable by hand. This column is what lets ONE prompt serve
    # every document type: everything that differs between a PRD and a CI/CD
    # runbook is "what sections, what evidence, what diagrams" — data, not
    # control flow. A suggested document has no Python constant and never will,
    # so a parameterized prompt is required regardless; keeping a second copy of
    # the brief in code would only be a consistency bug waiting to happen.
    guidance: Mapped[str | None] = mapped_column(Text)
    # Which evidence blocks app.services.repo_doc_gen.build_context assembles:
    # a subset of summary/commits/files/prs/sprints/tasks/milestones. Empty list
    # = everything. Keeps a Competitor_Analysis from being buried in sprint
    # noise, and gives a suggested document a place to declare its own needs.
    context_kinds: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )
    # The last free-text ask, persisted so a regenerate repeats the same
    # instruction and the UI can show what was requested (as TaskBreakdown does).
    instructions: Mapped[str | None] = mapped_column(Text)
    # Plain id list, not a FK table — same reasoning as
    # TaskBreakdown.reference_file_ids: deleting a project reference document
    # later must not invalidate the provenance of a document already generated.
    reference_file_ids: Mapped[list] = mapped_column(
        JSON, nullable=False, default=list, server_default="[]"
    )

    # NULL = never generated and never saved.
    storage_key: Mapped[str | None] = mapped_column(String(512))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Lets the tree say "not generated yet" without a storage round trip.
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    summary: Mapped[str | None] = mapped_column(Text)

    # Bumped on every content write, generated or manual. The editor sends the
    # rev it seeded from as `base_rev`, so a save that races a generation 409s
    # instead of silently overwriting it.
    rev: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | queued | running | ready | failed
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(128))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Last *manual* save. NULL = never hand-edited. The API derives
    # `hand_edited` from this and generated_at rather than storing it, so the UI
    # can warn before a regenerate throws someone's edits away.
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    repo: Mapped["GitRepo"] = relationship()
    folder: Mapped["RepoDocFolder | None"] = relationship()


class TaskBreakdown(Base, TimestampMixin):
    """An AI-drafted epic/task/subtask tree, staged before the user accepts it.

    The whole tree lives in the ``draft`` JSON column as a flat node list with
    string parent refs. Per-node rows would need their own parent/rank plumbing
    and CRUD to model something the user edits as one form and accepts
    atomically — and every other LLM result here is already staged as a JSON
    blob on an owning row (Commit.analysis, GitRepo.summary, ProjectMember.kpi,
    EvaluationSheet.axes).

    ``reference_file_ids`` is deliberately a plain id list, not a FK table:
    deleting a document afterwards shouldn't invalidate the provenance of a
    draft that was already accepted.
    """

    __tablename__ = "task_breakdowns"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    sprint_id: Mapped[int | None] = mapped_column(ForeignKey("sprints.id", ondelete="SET NULL"))
    # When set, accepted nodes are parented under this task instead of being
    # created at top level — "break this epic down" rather than "plan this doc".
    parent_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    instructions: Mapped[str | None] = mapped_column(Text)
    reference_file_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed | accepted
    draft: Mapped[dict | None] = mapped_column(JSON)  # {"nodes": [...]}
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(128))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_task_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    project: Mapped["Project"] = relationship()
    sprint: Mapped["Sprint"] = relationship()
    parent_task: Mapped["Task"] = relationship()


class SprintSnapshot(Base, TimestampMixin):
    """One day's reading of a sprint's scope, for the burndown chart.

    Burndown can't be reconstructed from current state — you need what remained
    on each day — so it has to be sampled. Upserted both by the daily scheduler
    job and on every burndown read, so a dev instance with the scheduler off
    still accumulates history.
    """

    __tablename__ = "sprint_snapshots"
    __table_args__ = (
        UniqueConstraint("sprint_id", "snapshot_date", name="uq_sprint_snapshot_day"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sprint_id: Mapped[int] = mapped_column(ForeignKey("sprints.id", ondelete="CASCADE"))
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_points: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    remaining_points: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    completed_points: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    total_tasks: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    completed_tasks: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # True when this row was reconstructed after the fact rather than sampled on
    # the day. Scope changes can't be recovered that way, so the UI says so.
    backfilled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    sprint: Mapped["Sprint"] = relationship(back_populates="snapshots")


class Spec(Base, TimestampMixin):
    """A specification whose requirements are tracked against the work.

    Comes from an uploaded reference document (`source="document"`), from a
    spec folder in a repository (`source="repo"`, synced, read-only here), or
    from an approved project document (`source="authored"`: BRD/PRD/SRS,
    re-extracted each time the document is approved, read-only here).
    `version` counts applied revisions; see app.services.specs for how a new
    version is compared with the last.
    """

    __tablename__ = "specs"
    __table_args__ = (Index("ix_specs_project_id", "project_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="document")
    # source="document": the current version's file. SET NULL keeps the spec
    # (and its requirements) if someone tidies the file away.
    reference_file_id: Mapped[int | None] = mapped_column(
        ForeignKey("reference_files.id", ondelete="SET NULL")
    )
    # source="authored": the lifecycle document it is extracted from.
    project_doc_id: Mapped[int | None] = mapped_column(
        ForeignKey("project_docs.id", ondelete="SET NULL"), unique=True
    )
    # source="repo": where it lives (filled in by repo sync).
    repo_id: Mapped[int | None] = mapped_column(ForeignKey("git_repos.id", ondelete="CASCADE"))
    path: Mapped[str | None] = mapped_column(String(1024))
    ref: Mapped[str | None] = mapped_column(String(255))

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )  # draft | approved
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    content_hash: Mapped[str | None] = mapped_column(String(64))

    # Requirement extraction (LLM for documents, parser for repo specs).
    extract_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    extract_error: Mapped[str | None] = mapped_column(Text)
    extract_model: Mapped[str | None] = mapped_column(String(128))
    # A file waiting to become the next version (set by "upload new version",
    # promoted to reference_file_id once its requirements are applied).
    pending_file_id: Mapped[int | None] = mapped_column(
        ForeignKey("reference_files.id", ondelete="SET NULL")
    )
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # source="repo" extras: plan.md as-is, and tasks.md parsed with each line's
    # match in the tracker: [{"key": "T012", "text", "done", "story",
    # "requirement_keys": [...], "task_id": int|null, "match": "key"|"title"|null}].
    plan_markdown: Mapped[str | None] = mapped_column(Text)
    repo_tasks: Mapped[list | None] = mapped_column(JSON)
    # The folder vanished from the repo on the last sync; kept, not deleted, so
    # the links and history survive a rename or a branch hiccup.
    missing_in_repo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    project: Mapped["Project"] = relationship()
    repo: Mapped["GitRepo | None"] = relationship()
    reference_file: Mapped["ReferenceFile | None"] = relationship(
        foreign_keys=[reference_file_id]
    )
    project_doc: Mapped["ProjectDoc | None"] = relationship()
    requirements: Mapped[list["Requirement"]] = relationship(
        back_populates="spec", cascade="all, delete-orphan", order_by="Requirement.rank"
    )


class SpecRevision(Base, TimestampMixin):
    """The text of each applied version, so versions can be compared later."""

    __tablename__ = "spec_revisions"
    __table_args__ = (UniqueConstraint("spec_id", "version", name="uq_spec_revision"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    spec_id: Mapped[int] = mapped_column(ForeignKey("specs.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    reference_file_id: Mapped[int | None] = mapped_column(
        ForeignKey("reference_files.id", ondelete="SET NULL")
    )
    # {"added": n, "changed": n, "removed": n} against the previous version.
    changes: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class Requirement(Base, TimestampMixin):
    """One requirement of a spec. Its status is derived from linked tasks."""

    __tablename__ = "requirements"
    __table_args__ = (
        UniqueConstraint("spec_id", "key", name="uq_requirement_key"),
        Index("ix_requirements_spec_id", "spec_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    spec_id: Mapped[int] = mapped_column(ForeignKey("specs.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    # "document": the spec numbers it (FR-001, 4.2) — stable across versions, so
    # versions match on it. "generated": we numbered it (R-3) — versions match
    # on text similarity instead, and the old key is kept.
    key_origin: Mapped[str] = mapped_column(
        String(16), nullable=False, default="generated", server_default="generated"
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default="functional", server_default="functional"
    )  # functional | non_functional | user_story | constraint
    priority: Mapped[str | None] = mapped_column(String(16))  # must | should | could
    # [{"text": str, "verified": bool, "verified_by": str|null, "verified_at": iso|null}]
    acceptance_criteria: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    source_excerpt: Mapped[str | None] = mapped_column(Text)
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Against the previous version: unchanged | added | changed | removed.
    change_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unchanged", server_default="unchanged"
    )
    changed_in_version: Mapped[int | None] = mapped_column(Integer)
    # AI check of the acceptance criteria against linked work (see
    # app.services.spec_verify): {"criteria": [{"text", "verdict", "evidence"}],
    # "summary", "model", "checked_at"}. Suggestions only — a person still
    # ticks each criterion. Cleared when the requirement changes.
    ai_check: Mapped[dict | None] = mapped_column(JSON)
    ai_check_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed
    ai_check_error: Mapped[str | None] = mapped_column(Text)

    spec: Mapped["Spec"] = relationship(back_populates="requirements")
    task_links: Mapped[list["RequirementTask"]] = relationship(
        back_populates="requirement", cascade="all, delete-orphan"
    )


class RequirementTask(Base, TimestampMixin):
    """A task that implements (part of) a requirement. Many-to-many."""

    __tablename__ = "requirement_tasks"
    __table_args__ = (
        UniqueConstraint("requirement_id", "task_id", name="uq_requirement_task"),
        Index("ix_requirement_tasks_task_id", "task_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey("requirements.id", ondelete="CASCADE")
    )
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    origin: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )  # manual | ai | repo | key_match
    # Set when the requirement changes or is removed after the link was made:
    # someone should check the task still matches what the spec now says.
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    requirement: Mapped["Requirement"] = relationship(back_populates="task_links")
    task: Mapped["Task"] = relationship()


class ProjectDoc(Base, TimestampMixin):
    """An authored lifecycle document (BRD, PRD, SRS, SDD, RFP, UAT plan).

    `markdown` is the working copy people edit. Specs and the generated plan
    only ever read the approved revision (`approved_revision_id`), so editing
    an approved document doesn't change what downstream work is built from
    until it is approved again.
    """

    __tablename__ = "project_docs"
    __table_args__ = (UniqueConstraint("project_id", "kind", name="uq_project_doc_kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # brd|prd|srs|sdd|rfp|uat
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    markdown: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Bumped on every save; a save carrying an older rev is refused (409).
    rev: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )  # draft | in_review | approved
    approved_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey("project_doc_revisions.id", ondelete="SET NULL", use_alter=True)
    )
    gen_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | queued | running | ready | failed
    gen_error: Mapped[str | None] = mapped_column(Text)
    gen_model: Mapped[str | None] = mapped_column(String(128))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship()
    approved_revision: Mapped["ProjectDocRevision | None"] = relationship(
        foreign_keys=[approved_revision_id]
    )


class ProjectDocRevision(Base, TimestampMixin):
    """An immutable snapshot: written on approval and after each AI draft."""

    __tablename__ = "project_doc_revisions"
    __table_args__ = (UniqueConstraint("doc_id", "version", name="uq_project_doc_revision"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("project_docs.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    markdown: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # approval | ai_draft
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(320))


class ProjectPlan(Base, TimestampMixin):
    """The plan generated from a project's approved documents, until accepted.

    One per project. `draft` holds milestones (with their deliverables), the
    epic/story tree (breakdown node format plus each epic's `milestone` key)
    and risks; the sprint schedule is not stored but computed from the draft
    and the project's planning window on every read (app.services.project_plan),
    so changing the velocity or dates re-plans instantly. Accepting creates the
    sprints, milestones, tasks, deliverables and risks; `created` keeps their ids.
    """

    __tablename__ = "project_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )  # none | running | ready | failed | accepted
    instructions: Mapped[str | None] = mapped_column(Text)
    draft: Mapped[dict | None] = mapped_column(JSON)
    # {kind: approved revision version} of the documents it was generated from.
    source_revisions: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(128))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by: Mapped[str | None] = mapped_column(String(320))
    # {"sprint_ids": [...], "milestone_ids", "task_ids", "deliverable_ids", "risk_ids"}
    created: Mapped[dict | None] = mapped_column(JSON)
    # Push to Jira (app.services.jira_push): none | running | done | partial | failed,
    # and one log entry per item: {"kind", "local_id", "name", "result":
    # created|existing|skipped|failed, "key", "note"}.
    push_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    push_log: Mapped[list | None] = mapped_column(JSON)
    push_error: Mapped[str | None] = mapped_column(Text)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project"] = relationship()


class Risk(Base, TimestampMixin):
    """One entry in the project's risk register. Score = likelihood × impact."""

    __tablename__ = "risks"
    __table_args__ = (
        Index("ix_risk_project_id", "project_id"),
        UniqueConstraint("project_id", "key", name="uq_risk_project_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(32), nullable=False)  # RISK-001
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # schedule | technical | scope | resource | security | compliance | vendor | business
    category: Mapped[str | None] = mapped_column(String(32))
    likelihood: Mapped[int] = mapped_column(Integer, nullable=False, default=3)  # 1–5
    impact: Mapped[int] = mapped_column(Integer, nullable=False, default=3)      # 1–5
    owner_member_id: Mapped[int | None] = mapped_column(
        ForeignKey("members.id", ondelete="SET NULL")
    )
    mitigation: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="open", server_default="open"
    )  # open | mitigating | closed | accepted
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )  # plan | manual
    requirement_keys: Mapped[list] = mapped_column(JSON, default=list)

    owner: Mapped["Member | None"] = relationship()
