"""Project brief and authored lifecycle documents."""
from __future__ import annotations

from app.api.routes import project_docs as routes
from app.models import ProjectDoc, Requirement, RequirementTask, Spec, StatusCategory, Task
from app.services import analyzers, project_docs, specs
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


def test_edit_review_approve_flow(as_role, world, monkeypatch):
    jobs = []
    monkeypatch.setattr(routes, "run_in_session", lambda fn, *a: jobs.append(fn.__name__))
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

    # The first approval queued its spec's extraction; that job never ran here, so
    # the second approval is left for the still-"running" extraction to pick up.
    assert jobs == ["extract_document_spec"]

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
    prompt = fake.prompts[-1]  # earlier: the approved BRD's spec extraction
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


# ------------------------------------------------------- approved → spec


class _Extractor:
    """Fake analyzer for spec extraction: returns `self.reqs` as requirements."""

    def __init__(self, reqs):
        self.reqs, self.prompts = reqs, []
        self.on_call = None

    def analyze(self, prompt):
        self.prompts.append(prompt)
        if self.on_call:
            self.on_call(len(self.prompts))
        return AnalyzerResult(data={"requirements": [dict(r) for r in self.reqs]}, model="fake")


def _req(key, statement, kind="functional"):
    return {"key": key, "title": f"{key} title", "statement": statement, "kind": kind,
            "priority": "must", "acceptance_criteria": [], "source_excerpt": statement}


def _write_and_approve(client, doc_id, markdown):
    rev = client.get(f"/api/project-docs/{doc_id}").json()["rev"]
    assert client.put(f"/api/project-docs/{doc_id}/content",
                      json={"markdown": markdown, "base_rev": rev}).status_code == 200
    r = client.post(f"/api/project-docs/{doc_id}/approve", json={})
    assert r.status_code == 200, r.text
    return r.json()


def test_approving_a_prd_tracks_it_as_a_read_only_spec(as_role, world, db, monkeypatch):
    monkeypatch.setattr(routes, "run_in_session", lambda fn, *a: fn(db, *a))
    fake = _Extractor([_req("US-001", "Shoppers pay in one click", "user_story"),
                       _req("PR-001", "The product must store cards")])
    monkeypatch.setattr(analyzers, "get_analyzer", lambda *a, **k: fake)
    pid = world["project"]
    vp = as_role("vp_product")
    docs = _docs(vp, pid)

    doc = _write_and_approve(vp, docs["prd"]["id"], "# PRD\n### US-001 - Pay (Priority: P1)")
    assert "US-001 - Pay" in fake.prompts[0]          # the approved text was extracted
    spec = vp.get(f"/api/specs/{doc['spec_id']}").json()
    assert vp.get(f"/api/project-docs/{doc['id']}").json()["spec_extract_status"] == "ready"
    assert spec["source"] == "authored" and spec["project_doc_kind"] == "prd"
    assert spec["status"] == "approved" and spec["version"] == 1
    assert spec["filename"] == "Product Requirements Document (PRD)"
    assert [r["key"] for r in spec["requirements"]] == ["US-001", "PR-001"]

    # Read-only in Specs: change the document instead.
    sid = spec["id"]
    req_id = spec["requirements"][0]["id"]
    assert vp.post(f"/api/specs/{sid}/requirements",
                   json={"title": "x", "statement": "y"}).status_code == 409
    assert vp.patch(f"/api/requirements/{req_id}", json={"title": "x"}).status_code == 409
    assert vp.patch(f"/api/specs/{sid}", json={"status": "draft"}).status_code == 409
    up = vp.post(f"/api/specs/{sid}/versions", files={"file": ("p.md", b"# x", "text/markdown")})
    assert up.status_code == 409

    # Its requirements are what breakdowns/plans built from the document see.
    keys = {r.key for r in specs.requirements_for_sources(db, doc_ids=[docs["prd"]["id"]])}
    assert keys == {"US-001", "PR-001"}
    assert specs.requirements_for_sources(db) == []


def test_reapproval_is_the_next_spec_version(as_role, world, db, monkeypatch):
    monkeypatch.setattr(routes, "run_in_session", lambda fn, *a: fn(db, *a))
    fake = _Extractor([_req("FR-001", "The system MUST log in with email"),
                       _req("FR-002", "The system MUST lock after 5 failures")])
    monkeypatch.setattr(analyzers, "get_analyzer", lambda *a, **k: fake)
    pid = world["project"]
    pm = as_role("project_manager")
    srs_id = _docs(pm, pid)["srs"]["id"]
    spec_id = _write_and_approve(pm, srs_id, "# SRS\n- **FR-001**: email")["spec_id"]

    fr1 = db.query(Requirement).filter_by(spec_id=spec_id, key="FR-001").one()
    task = Task(project_id=pid, title="Login", source="local", status="To Do",
                status_category=StatusCategory.todo)
    db.add(task)
    db.flush()
    db.add(RequirementTask(requirement_id=fr1.id, task_id=task.id, origin="manual"))
    db.commit()

    fake.reqs = [_req("FR-001", "The system MUST log in with email or SSO"),
                 _req("FR-002", "The system MUST lock after 5 failures")]
    doc = _write_and_approve(pm, srs_id, "# SRS\n- **FR-001**: email or SSO")
    assert doc["spec_id"] == spec_id                   # same spec, next version
    spec = pm.get(f"/api/specs/{spec_id}").json()
    assert spec["version"] == 2
    by_key = {r["key"]: r for r in spec["requirements"]}
    assert by_key["FR-001"]["change_state"] == "changed"
    assert by_key["FR-002"]["change_state"] == "unchanged"
    assert by_key["FR-001"]["tasks"][0]["needs_review"]


def test_only_brd_prd_srs_become_specs(as_role, world, db, monkeypatch):
    jobs = []
    monkeypatch.setattr(routes, "run_in_session", lambda fn, *a: jobs.append(fn.__name__))
    vp = as_role("vp_product")
    doc = _write_and_approve(vp, _docs(vp, world["project"])["sdd"]["id"], "# SDD\nDesign")
    assert doc["spec_id"] is None and jobs == []
    assert db.query(Spec).count() == 0


def test_reapproval_during_extraction_is_picked_up(world, db, monkeypatch):
    """Approved again while the spec was being read: the run reads the new text too."""
    pid = world["project"]
    fake = _Extractor([_req("BR-001", "Cut checkout time")])
    monkeypatch.setattr(analyzers, "get_analyzer", lambda *a, **k: fake)
    brd = project_docs.ensure_doc_set(db, pid)[0]
    brd.markdown = "# BRD\n- **BR-001**: Cut checkout time"
    project_docs.approve(db, brd, "vp@t.dev", None)
    spec = specs.track_approved_doc(db, brd)

    def reapprove(n):
        if n == 1:
            brd.markdown = "# BRD\n- **BR-001**: Cut checkout time in half"
            project_docs.approve(db, brd, "vp@t.dev", None)
            fake.reqs = [_req("BR-001", "Cut checkout time in half")]
            # A second track while running doesn't start another job.
            assert specs.track_approved_doc(db, brd) is None

    fake.on_call = reapprove
    specs.extract_document_spec(db, spec.id)
    db.refresh(spec)
    assert spec.extract_error is None
    assert len(fake.prompts) == 2 and spec.version == 2 and spec.extract_status == "ready"
    assert "in half" in fake.prompts[1]
    assert spec.requirements[0].statement == "Cut checkout time in half"
