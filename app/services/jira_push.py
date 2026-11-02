"""Push an accepted project plan to Jira: versions, epics and stories, sprints.

Runs as a background job over what the plan's accept created
(ProjectPlan.created), in dependency order:

1. each milestone becomes a Jira version (release) — Milestone.external_version_id;
2. each epic, then its stories (parent = the epic, fixVersion = the milestone's
   version, story points) — Task.external_key;
3. each sprint is created on the board and its stories moved in —
   Sprint.external_id, and the sprint becomes source="sync".

Idempotent: anything that already has its Jira id is skipped, so a push that
failed half-way is simply run again. Tasks keep source="local" with their new
key; the next Jira sync adopts them (sync._upsert_task) rather than adding a
second row, so requirement links, milestones and deliverables stay attached.

One item failing doesn't stop the rest; every item gets a log entry. Fields a
site doesn't allow on its create screen (story points, fix versions, labels,
parent) are dropped and retried once, with a note, rather than failing the
issue.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.connectors.base import ConnectorError
from app.connectors.jira import JiraConnector, JiraWriteError, text_to_adf
from app.connectors.registry import build_connector
from app.models import Integration, IntegrationType, Milestone, ProjectPlan, Sprint, Task
from app.services import tasks as tasks_svc

log = logging.getLogger(__name__)

PLAN_LABEL = "project-plan"
# Fields we can live without if the site's create screen doesn't have them.
_FIELD_NAMES = {"fixVersions": "fix version", "labels": "label", "parent": "parent epic"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def jira_integration(db: Session, project_id: int) -> Integration | None:
    return db.execute(
        select(Integration).where(Integration.project_id == project_id,
                                  Integration.type == IntegrationType.jira,
                                  Integration.enabled.is_(True))
        .order_by(Integration.id)
    ).scalars().first()


def readiness(db: Session, project_id: int) -> tuple[str | None, bool]:
    """(why a push can't run, or None; whether sprints can be created too)."""
    integration = jira_integration(db, project_id)
    if integration is None:
        return "Connect Jira under Integrations first.", False
    config = integration.config or {}
    if not config.get("project_key"):
        return "Set the Jira integration's project_key — issues are created in that project.", False
    return None, bool(config.get("board_id"))


def claim(db: Session, plan: ProjectPlan) -> bool:
    if plan.status != "accepted":
        raise HTTPException(409, "Accept the plan before pushing it to Jira.")
    reason, _ = readiness(db, plan.project_id)
    if reason:
        raise HTTPException(400, reason)
    claimed = db.execute(
        update(ProjectPlan)
        .where(ProjectPlan.id == plan.id, ProjectPlan.push_status != "running")
        .values(push_status="running", push_error=None, push_log=[])
    )
    db.commit()
    db.refresh(plan)
    return claimed.rowcount > 0


class _Log:
    def __init__(self, plan: ProjectPlan, db: Session):
        self.plan, self.db, self.entries = plan, db, []

    def add(self, kind: str, local_id: int, name: str, result: str, key: str | None = None,
            note: str | None = None) -> None:
        self.entries.append({"kind": kind, "local_id": local_id, "name": name, "result": result,
                             "key": key, "note": note})
        # Committed per item, so the page can show progress and a crash keeps what was made.
        self.plan.push_log = list(self.entries)
        self.db.commit()

    @property
    def failed(self) -> int:
        return sum(1 for e in self.entries if e["result"] == "failed")


def _create_issue(conn: JiraConnector, project_key: str, fields: dict, sp_field: str) -> tuple[str, list[str]]:
    """Create, dropping optional fields Jira rejects (once each). Returns (key, notes)."""
    notes: list[str] = []
    for _ in range(4):
        try:
            return conn.create_issue(project_key, fields), notes
        except JiraWriteError as exc:
            errors = exc.field_errors
            if "issuetype" in errors and fields["issuetype"]["name"] != "Task":
                notes.append(f"issue type {fields['issuetype']['name']!r} not available; created as Task")
                fields["issuetype"] = {"name": "Task"}
                continue
            optional = [f for f in errors if f in fields and (f in _FIELD_NAMES or f == sp_field)]
            if not optional:
                raise
            for f in optional:
                fields.pop(f)
                notes.append(f"{'story points' if f == sp_field else _FIELD_NAMES[f]} not settable here; left out")
    raise ConnectorError("Jira kept rejecting the issue.")


def _issue_fields(task: Task, parent_key: str | None, version_id: str | None, sp_field: str) -> dict:
    text = task.description or ""
    if task.acceptance_criteria:
        text = f"{text}\n\nAcceptance criteria:\n{task.acceptance_criteria}".strip()
    is_epic = (task.issue_type or "").lower() == "epic"
    fields: dict = {
        "summary": task.title[:255],
        "issuetype": {"name": "Epic" if is_epic else (task.issue_type or "Story")},
        "labels": [PLAN_LABEL],
    }
    if (adf := text_to_adf(text)) is not None:
        fields["description"] = adf
    if parent_key:
        fields["parent"] = {"key": parent_key}
    if version_id:
        fields["fixVersions"] = [{"id": version_id}]
    if task.story_points is not None and not is_epic:
        fields[sp_field] = task.story_points
    return fields


def push_plan(db: Session, plan_id: int) -> None:
    """Background job. Never raises — the outcome lands on the plan."""
    plan = db.get(ProjectPlan, plan_id)
    if plan is None:
        return
    entries = _Log(plan, db)
    try:
        integration = jira_integration(db, plan.project_id)
        if integration is None:
            raise ConnectorError("The Jira integration was removed.")
        conn = build_connector(integration)
        config = integration.config or {}
        project_key = config["project_key"]
        sp_field = config.get("story_points_field", "customfield_10016")
        created = plan.created or {}

        # 1. Milestones -> versions.
        milestones = db.execute(
            select(Milestone).where(Milestone.id.in_(created.get("milestone_ids") or [-1]))
            .order_by(Milestone.rank)
        ).scalars().all()
        jira_project_id = conn.project_id(project_key) if any(
            not m.external_version_id for m in milestones) else None
        for m in milestones:
            if m.external_version_id:
                entries.add("version", m.id, m.name, "existing", m.external_version_id)
                continue
            try:
                m.external_version_id = conn.create_version(
                    jira_project_id, m.name, start=m.start_date, release=m.target_date,
                    description=m.description)
                entries.add("version", m.id, m.name, "created", m.external_version_id)
            except ConnectorError as exc:
                db.rollback()
                entries.add("version", m.id, m.name, "failed", note=str(exc)[:500])

        # 2. Epics, then stories (ids ascend parents-first: accept inserted them that way).
        tasks = db.execute(
            select(Task).where(Task.id.in_(created.get("task_ids") or [-1])).order_by(Task.id)
        ).scalars().all()
        versions = {m.id: m.external_version_id for m in milestones}
        for task in tasks:
            label = tasks_svc.task_label(task)
            kind = "epic" if (task.issue_type or "").lower() == "epic" else "story"
            if task.external_key:
                entries.add(kind, task.id, task.title, "existing", task.external_key)
                continue
            parent = db.get(Task, task.parent_id) if task.parent_id else None
            if parent is not None and not parent.external_key:
                entries.add(kind, task.id, task.title, "failed",
                            note=f"its parent {tasks_svc.task_label(parent)} isn't in Jira yet")
                continue
            fields = _issue_fields(task, parent.external_key if parent else None,
                                   versions.get(task.milestone_id), sp_field)
            try:
                key, notes = _create_issue(conn, project_key, fields, sp_field)
                task.external_key = key
                task.updated_at_src = _now()
                entries.add(kind, task.id, task.title, "created", key, "; ".join(notes) or None)
            except ConnectorError as exc:
                db.rollback()
                log.warning("Pushing %s failed: %s", label, exc)
                entries.add(kind, task.id, task.title, "failed", note=str(exc)[:500])

        # 3. Sprints on the board, with their stories moved in.
        sprints = db.execute(
            select(Sprint).where(Sprint.id.in_(created.get("sprint_ids") or [-1]))
            .order_by(Sprint.start_date, Sprint.id)
        ).scalars().all()
        has_board = bool(config.get("board_id"))
        for sprint in sprints:
            if not has_board:
                entries.add("sprint", sprint.id, sprint.name,
                            "existing" if sprint.external_id else "skipped", sprint.external_id,
                            None if sprint.external_id else
                            "no board_id on the Jira integration; plan the sprint in Jira by hand")
                continue
            keys = db.execute(
                select(Task.external_key).where(Task.sprint_id == sprint.id,
                                                Task.external_key.is_not(None))
            ).scalars().all()
            try:
                result = "existing"
                if not sprint.external_id:
                    sprint_id = conn.create_sprint(sprint.name, start=sprint.start_date,
                                                   end=sprint.end_date, goal=sprint.goal)
                    # The board's sprint now; sync keeps it up to date from here.
                    sprint.external_id, sprint.source, result = sprint_id, "sync", "created"
                    db.commit()
                # Moving is idempotent, so a retry also finishes a move that failed.
                if keys:
                    conn.move_to_sprint(sprint.external_id, list(keys))
                entries.add("sprint", sprint.id, sprint.name, result, sprint.external_id,
                            f"{len(keys)} issue(s) in the sprint")
            except ConnectorError as exc:
                db.rollback()
                entries.add("sprint", sprint.id, sprint.name, "failed", sprint.external_id,
                            str(exc)[:500])

        plan.push_status = "partial" if entries.failed else "done"
        plan.pushed_at = _now()
        db.commit()
    except Exception as exc:  # noqa: BLE001 - failures land on the row
        db.rollback()
        log.warning("Pushing plan %s to Jira failed: %s", plan_id, exc)
        plan = db.get(ProjectPlan, plan_id)
        if plan is not None:
            plan.push_status = "failed"
            plan.push_error = str(exc)[:1000] or exc.__class__.__name__
            db.commit()
