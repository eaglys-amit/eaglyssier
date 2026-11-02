"""Project brief and authored lifecycle documents."""
from __future__ import annotations

from app.api.routes import project_docs as routes
from app.models import ProjectDoc
from app.services import analyzers, project_docs
from app.services.analyzers import AnalyzerError, AnalyzerResult
from app.services.project_doc_templates import KINDS


def _docs(client, pid):
    return {d["kind"]: d for d in client.get(f"/api/projects/{pid}/docs").json()}


def test_doc_set_is_created_in_lifecycle_order(as_role, world):
    docs = as_role("developer").get(f"/api/projects/{world['project']}/docs").json()
    assert [d["kind"] for d in docs] == list(KINDS)
    assert all(d["status"] == "draft" and not d["has_content"] for d in docs)
    prd = next(d for d in docs if d["kind"] == "prd")
    assert prd["depends_on"] == ["brd"]


def test_brief(as_role, world):
    pid = world["project"]
    url = f"/api/projects/{pid}/brief"
    assert as_role("developer").put(url, json={"brief": "x"}).status_code == 403
    r = as_role("vp_product").put(url, json={"brief": "Checkout revamp", "planned_start": "2026-11-09",
                                             "planned_end": "2027-03-31", "sprint_length_days": 14})
    assert r.status_code == 200 and r.json()["brief"] == "Checkout revamp"
    # Partial update keeps the other fields.
    r = as_role("vp_product").put(url, json={"planned_velocity": 30})
    assert r.json()["brief"] == "Checkout revamp" and r.json()["planned_velocity"] == 30
    bad = as_role("vp_product").put(url, json={"planned_start": "2027-05-01", "planned_end": "2027-04-01"})
    assert bad.status_code == 400


def test_edit_review_approve_flow(as_role, world):
    pid = world["project"]
    tl, pm = as_role("tech_lead"), as_role("project_manager")
    brd = _docs(tl, pid)["brd"]
    url = f"/api/project-docs/{brd['id']}"

    assert tl.post(f"{url}/submit").status_code == 400  # still the bare outline
    r = tl.put(f"{url}/content", json={"markdown": "# BRD\n- **BR-001**: Faster checkout", "base_rev": 0})
    assert r.status_code == 200 and r.json()["rev"] == 1 and r.json()["has_content"]
    assert tl.put(f"{url}/content", json={"markdown": "stale", "base_rev": 0}).status_code == 409

    assert tl.post(f"{url}/submit").json()["status"] == "in_review"
    assert tl.post(f"{url}/approve", json={}).status_code == 403          # tech leads can't approve
    assert as_role("developer").put(f"{url}/content", json={"markdown": "x", "base_rev": 1}).status_code == 403

    r = pm.post(f"{url}/approve", json={"note": "Signed off"})
    assert r.status_code == 200
    doc = r.json()
    assert doc["status"] == "approved" and doc["approved_version"] == 1
    assert doc["approved_by"] == "project_manager@t.dev"
    assert pm.post(f"{url}/approve", json={}).status_code == 409          # nothing new to approve

    # Editing after approval: still approved, but flagged; the approved text is unchanged.
    tl.put(f"{url}/content", json={"markdown": "# BRD v2\n- **BR-001**: Faster", "base_rev": 1})
    doc = tl.get(url).json()
    assert doc["status"] == "approved" and doc["unapproved_changes"]
    rev1 = tl.get(f"{url}/revisions/1").json()
    assert "Faster checkout" in rev1["markdown"]
    assert as_role("vp_product").post(f"{url}/approve", json={}).json()["approved_version"] == 2

    dl = tl.get(f"{url}/download")
    assert dl.status_code == 200 and dl.text.startswith("# BRD v2")


class _Fake:
    def __init__(self, data=None, error=None):
        self.data, self.error, self.prompts = data, error, []

    def analyze(self, prompt):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return AnalyzerResult(data=self.data, model="fake")


def test_ai_draft_uses_brief_and_dependencies(as_role, world, db, monkeypatch):
    monkeypatch.setattr(routes, "run_in_session", lambda fn, *a: fn(db, *a))
    fake = _Fake({"lines": ["# PRD", "", "### US-001 - Pay fast (Priority: P1)"], "summary": "PRD draft"})
    monkeypatch.setattr(analyzers, "get_analyzer", lambda *a, **k: fake)
    pid = world["project"]
    vp = as_role("vp_product")
    vp.put(f"/api/projects/{pid}/brief", json={"brief": "Make checkout one-click."})
    docs = _docs(vp, pid)
    # BRD approved, so the PRD draft builds on its approved text.
    vp.put(f"/api/project-docs/{docs['brd']['id']}/content",
           json={"markdown": "# BRD\n- **BR-001**: Cut checkout time in half", "base_rev": 0})
    vp.post(f"/api/project-docs/{docs['brd']['id']}/approve", json={})

    r = vp.post(f"/api/project-docs/{docs['prd']['id']}/draft", json={"instructions": "Mobile first"})
    assert r.status_code == 202
    prompt = fake.prompts[0]
    assert "Make checkout one-click." in prompt
    assert "Cut checkout time in half" in prompt and "(approved)" in prompt
    assert "Mobile first" in prompt and "US-001" in prompt  # key rules included

    prd = vp.get(f"/api/project-docs/{docs['prd']['id']}").json()
    assert prd["gen_status"] == "ready" and prd["markdown"].startswith("# PRD")
    assert prd["revisions"][0]["kind"] == "ai_draft" and prd["revisions"][0]["note"] == "PRD draft"


def test_draft_all_runs_in_order_and_records_failures(as_role, world, db, monkeypatch):
    monkeypatch.setattr(routes, "run_in_session", lambda fn, *a: fn(db, *a))
    order = []

    class Ordered:
        def analyze(self, prompt):
            title = prompt.split("Document to write: ", 1)[1].splitlines()[0]
            order.append(title.split("(")[-1].rstrip(")"))
            if "UAT" in title:
                raise AnalyzerError("not logged in")
            return AnalyzerResult(data={"lines": ["# Doc", "text"]}, model="fake")

    monkeypatch.setattr(analyzers, "get_analyzer", lambda *a, **k: Ordered())
    pid = world["project"]
    r = as_role("project_manager").post(f"/api/projects/{pid}/docs/draft-all")
    assert r.status_code == 202
    assert order == ["BRD", "PRD", "SRS", "SDD", "RFP", "UAT"]
    docs = _docs(as_role("project_manager"), pid)
    assert docs["srs"]["gen_status"] == "ready" and docs["srs"]["has_content"]
    assert docs["uat"]["gen_status"] == "failed" and "not logged in" in docs["uat"]["gen_error"]
    # Nothing left unwritten except the failed one, which can be retried.
    db.expire_all()
    assert project_docs.queue_missing(db, pid) == [db.query(ProjectDoc).filter_by(project_id=pid, kind="uat").one().id]
