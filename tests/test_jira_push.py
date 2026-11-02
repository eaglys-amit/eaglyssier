"""Pushing an accepted plan to Jira, against a fake Jira (httpx.MockTransport)."""
from __future__ import annotations

import json

import httpx

from app.api.routes import project_plan as plan_routes
from app.connectors.jira import JiraConnector
from app.models import Integration, IntegrationType, Milestone, ProjectPlan, RequirementTask, Sprint, Task
from app.services import jira_push, sync
from app.connectors.registry import build_connector
from app.services.crypto import encrypt
from tests.test_project_plan import _approve_prd, _setup


class FakeJira:
    """Just enough of Jira Cloud: versions, issues, sprints, and reading them back."""

    def __init__(self, *, reject_points=False, fail_summary=None):
        self.versions, self.issues, self.sprints, self.moves = {}, {}, {}, {}
        self.reject_points, self.fail_summary = reject_points, fail_summary
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        self.calls.append((method, path))
        if path == "/rest/api/3/project/ALPHA":
            return httpx.Response(200, json={"id": "10000"})
        if method == "POST" and path == "/rest/api/3/version":
            vid = str(500 + len(self.versions))
            self.versions[vid] = body
            return httpx.Response(201, json={"id": vid})
        if method == "POST" and path == "/rest/api/3/issue":
            fields = body["fields"]
            if fields["summary"] == self.fail_summary:
                return httpx.Response(400, json={"errorMessages": ["Jira is down for this one"]})
            if self.reject_points and "customfield_10016" in fields:
                return httpx.Response(400, json={"errors": {
                    "customfield_10016": "Field cannot be set. It is not on the appropriate screen."}})
            key = f"ALPHA-{len(self.issues) + 1}"
            self.issues[key] = fields
            return httpx.Response(201, json={"id": "1", "key": key})
        if method == "POST" and path == "/rest/agile/1.0/sprint":
            sid = str(70 + len(self.sprints))
            self.sprints[sid] = body
            return httpx.Response(201, json={"id": int(sid)})
        if method == "POST" and path.startswith("/rest/agile/1.0/sprint/"):
            sid = path.split("/")[-2]
            self.moves.setdefault(sid, set()).update(body["issues"])
            return httpx.Response(204)
        # --- reads, for the sync after the push
        if path == "/rest/agile/1.0/board/7/sprint":
            return httpx.Response(200, json={"isLast": True, "values": [
                {"id": int(sid), "name": s["name"], "state": "future"} for sid, s in self.sprints.items()]})
        if path == "/rest/api/3/status":
            return httpx.Response(200, json=[])
        if path == "/rest/api/3/search/jql":
            sprint_of = {k: sid for sid, keys in self.moves.items() for k in keys}
            return httpx.Response(200, json={"isLast": True, "issues": [
                {"key": k, "fields": {
                    "summary": f["summary"], "issuetype": f["issuetype"],
                    "status": {"name": "To Do", "statusCategory": {"key": "new"}},
                    "parent": f.get("parent"),
                    "customfield_10020": [{"id": int(sprint_of[k])}] if k in sprint_of else None,
                }} for k, f in self.issues.items()]})
        return httpx.Response(404, json={"errorMessages": [f"no fake for {method} {path}"]})


def _fake(monkeypatch, jira: FakeJira):
    def client(self):
        return httpx.Client(base_url="https://x.atlassian.net", transport=httpx.MockTransport(jira))
    monkeypatch.setattr(JiraConnector, "_client", client)


def _jira(db, pid, **config):
    db.add(Integration(project_id=pid, type=IntegrationType.jira, base_url="https://x.atlassian.net",
                       credentials_enc=encrypt("token"),
                       config={"email": "a@b.c", "project_key": "ALPHA", **config}))
    db.commit()


def _accepted(as_role, world, db, monkeypatch):
    pid, vp, _ = _setup(as_role, world, db, monkeypatch)
    _approve_prd(vp, pid)
    vp.post(f"/api/projects/{pid}/plan/generate", json={})
    pm = as_role("project_manager")
    assert pm.post(f"/api/projects/{pid}/plan/accept").status_code == 200
    monkeypatch.setattr(plan_routes, "run_in_session", lambda fn, *a: fn(db, *a))
    return pid, pm


def test_push_needs_an_accepted_plan_and_jira(as_role, world, db, monkeypatch):
    pid, vp, _ = _setup(as_role, world, db, monkeypatch)
    pm = as_role("project_manager")
    assert pm.post(f"/api/projects/{pid}/plan/push").status_code == 409   # nothing accepted
    _approve_prd(vp, pid)
    vp.post(f"/api/projects/{pid}/plan/generate", json={})
    pm.post(f"/api/projects/{pid}/plan/accept")
    plan = pm.get(f"/api/projects/{pid}/plan").json()
    assert "Connect Jira" in plan["push_blocker"]
    assert pm.post(f"/api/projects/{pid}/plan/push").status_code == 400
    assert vp.post(f"/api/projects/{pid}/plan/push").status_code == 403    # VP can't plan


def test_push_creates_versions_issues_and_sprints(as_role, world, db, monkeypatch):
    pid, pm = _accepted(as_role, world, db, monkeypatch)
    _jira(db, pid, board_id="7")
    jira = FakeJira(reject_points=True)
    _fake(monkeypatch, jira)
    assert pm.get(f"/api/projects/{pid}/plan").json()["push_sprints"]

    r = pm.post(f"/api/projects/{pid}/plan/push")
    assert r.status_code == 202
    plan = pm.get(f"/api/projects/{pid}/plan").json()
    assert plan["push_status"] == "done", plan["push_log"]

    # Milestones → versions, with dates.
    ms = {m.name: m for m in db.query(Milestone).filter_by(project_id=pid)}
    assert ms["MVP"].external_version_id == "500"
    assert jira.versions["500"] == {"projectId": 10000, "name": "MVP", "startDate": "2026-11-09",
                                    "releaseDate": "2026-11-22", "description": "Pay in one click"}
    # Epics first, then stories under them with the milestone's version.
    tasks = {t.title: t for t in db.query(Task).filter_by(project_id=pid)}
    epic, pay = tasks["Checkout"], tasks["Pay button"]
    assert epic.external_key == "ALPHA-1" and epic.source == "local"
    assert jira.issues["ALPHA-1"]["issuetype"] == {"name": "Epic"}
    story = jira.issues[pay.external_key]
    assert story["parent"] == {"key": "ALPHA-1"} and story["fixVersions"] == [{"id": "500"}]
    assert story["labels"] == ["project-plan"] and "customfield_10016" not in story  # dropped, noted
    entry = next(e for e in plan["push_log"] if e["kind"] == "story" and e["local_id"] == pay.id)
    assert entry["result"] == "created" and "story points" in entry["note"]
    # Sprints on the board, stories moved in; the sprint now belongs to sync.
    s1 = db.query(Sprint).filter_by(project_id=pid, name="Sprint 1").one()
    assert s1.external_id == "70" and s1.source == "sync"
    assert jira.moves["70"] == {pay.external_key}
    assert jira.sprints["70"]["originBoardId"] == 7

    # The next sync adopts the pushed rows instead of duplicating them.
    integration = db.query(Integration).one()
    # The issue-tracker half of sync_integration (whose run lock is Postgres-only).
    stats = sync._sync_issue_tracker(db, integration, build_connector(integration))
    db.commit()
    assert stats["adopted"] == 4 and stats["tasks"] == 4
    db.expire_all()
    assert db.query(Task).filter_by(project_id=pid).count() == 4
    pay = db.get(Task, pay.id)
    assert pay.source == "sync" and pay.sprint_id == s1.id and pay.parent_id == epic.id
    assert db.query(RequirementTask).filter_by(task_id=pay.id).count() == 1  # links survive
    assert db.query(Sprint).filter_by(project_id=pid).count() == 2


def test_failed_items_are_logged_and_a_retry_finishes(as_role, world, db, monkeypatch):
    pid, pm = _accepted(as_role, world, db, monkeypatch)
    _jira(db, pid)  # no board: sprints are skipped
    jira = FakeJira(fail_summary="Cards")
    _fake(monkeypatch, jira)

    pm.post(f"/api/projects/{pid}/plan/push")
    plan = pm.get(f"/api/projects/{pid}/plan").json()
    assert plan["push_status"] == "partial" and not plan["push_sprints"]
    results = {(e["kind"], e["name"]): e for e in plan["push_log"]}
    assert results[("epic", "Cards")]["result"] == "failed"
    assert "Jira is down" in results[("epic", "Cards")]["note"]
    assert "isn't in Jira yet" in results[("story", "Store card")]["note"]   # its epic failed
    assert results[("story", "Pay button")]["result"] == "created"
    assert results[("sprint", "Sprint 1")]["result"] == "skipped"
    created = len(jira.issues)

    jira.fail_summary = None
    pm.post(f"/api/projects/{pid}/plan/push")
    plan = pm.get(f"/api/projects/{pid}/plan").json()
    assert plan["push_status"] == "done"
    results = {(e["kind"], e["name"]): e["result"] for e in plan["push_log"]}
    assert results[("story", "Pay button")] == "existing" and results[("epic", "Cards")] == "created"
    assert results[("version", "MVP")] == "existing"
    assert len(jira.issues) == created + 2 and len(jira.versions) == 2   # nothing made twice


def test_push_job_failure_lands_on_the_plan(as_role, world, db, monkeypatch):
    pid, pm = _accepted(as_role, world, db, monkeypatch)
    _jira(db, pid)
    plan = db.query(ProjectPlan).filter_by(project_id=pid).one()
    assert jira_push.claim(db, plan)
    db.query(Integration).delete()
    db.commit()
    jira_push.push_plan(db, plan.id)
    db.refresh(plan)
    assert plan.push_status == "failed" and "removed" in plan.push_error
