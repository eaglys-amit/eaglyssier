"""Project plan from approved documents: scheduler, generation, edit, accept, risks."""
from __future__ import annotations

from datetime import date

from app.api.routes import project_docs as doc_routes
from app.api.routes import project_plan as plan_routes
from app.models import Deliverable, Milestone, Project, RequirementTask, Risk, Sprint, Task
from app.services import analyzers, project_plan
from app.services.analyzers import AnalyzerResult


# ---------------------------------------------------------------- scheduler

def _node(id, parent=None, points=None, milestone=None, level="task"):
    return {"id": id, "parent": parent, "level": level, "title": id, "story_points": points,
            "milestone": milestone, "requirement_keys": []}


def _draft():
    return {
        "milestones": [{"key": "M1", "name": "MVP", "deliverables": []},
                       {"key": "M2", "name": "Launch", "deliverables": []},
                       {"key": "M3", "name": "Nothing yet", "deliverables": []}],
        "nodes": [
            # Listed first but belongs to M2: scheduled after every M1 story.
            _node("e2", milestone="M2", level="epic"), _node("s4", "e2", 5),
            _node("e1", milestone="M1", level="epic"),
            _node("s1", "e1", 5), _node("s2", "e1", 3), _node("s3", "e1", 13),
            _node("loose", points=2),  # no milestone → the last one
        ],
        "risks": [],
    }


def test_schedule_fills_sprints_by_velocity_in_milestone_order():
    out = project_plan.schedule(_draft(), start=date(2026, 11, 9), end=date(2026, 12, 20),
                                sprint_length_days=14, velocity=10)
    sprints = out["sprints"]
    assert [s["node_ids"] for s in sprints] == [["s1", "s2"], ["s3"], ["s4", "loose"]]
    assert [s["points"] for s in sprints] == [8, 13, 7]   # 13 > velocity: a sprint to itself
    assert sprints[0]["start"] == date(2026, 11, 9) and sprints[0]["end"] == date(2026, 11, 22)
    ms = {m["key"]: m for m in out["milestones"]}
    assert ms["M1"]["target"] == date(2026, 12, 6) and ms["M1"]["start"] == date(2026, 11, 9)
    assert ms["M2"]["target"] == date(2026, 12, 20) and not ms["M2"]["over_end"]
    # M3's only work is the loose story; it lands in sprint 3 with M2.
    assert ms["M3"]["target"] == date(2026, 12, 20) and sprints[2]["milestones_due"] == ["M2", "M3"]
    assert out["node_sprint"]["e1"] == 0 and out["node_sprint"]["e2"] == 2
    assert out["total_points"] == 28 and not out["over_end"]


def test_schedule_flags_milestones_past_the_end():
    out = project_plan.schedule(_draft(), start=date(2026, 11, 9), end=date(2026, 12, 1),
                                sprint_length_days=7, velocity=40)
    assert len(out["sprints"]) == 1
    late = project_plan.schedule(_draft(), start=date(2026, 11, 9), end=date(2026, 11, 20),
                                 sprint_length_days=7, velocity=5)
    assert late["over_end"] and all(m["over_end"] for m in late["milestones"][1:])
    assert late["unestimated"] == 0


def test_default_velocity_counts_builders(db, world):
    project = db.get(Project, world["project"])
    s = project_plan.plan_settings(db, project)
    # One developer and one tech lead in the fixture.
    assert s["velocity"] == 16 and s["velocity_assumed"] and s["start_assumed"]
    assert s["start"].weekday() == 0 and s["start"] > date.today()


# --------------------------------------------------------------- generation

PLAN = {
    "milestones": [
        {"key": "M1", "name": "MVP", "goal": "Pay in one click",
         "deliverables": [{"name": "One-click checkout", "requirement_keys": ["US-001", "FR-999"]}]},
        {"key": "M2", "name": "Launch", "deliverables": [{"name": "Saved cards"}]},
    ],
    "nodes": [
        {"id": "e1", "parent": None, "level": "epic", "milestone": "M1", "title": "Checkout"},
        {"id": "s1", "parent": "e1", "level": "task", "title": "Pay button", "story_points": 4,
         "requirement_keys": ["US-001", "FR-999"]},
        {"id": "e2", "parent": None, "level": "epic", "milestone": "M9", "title": "Cards"},
        {"id": "s2", "parent": "e2", "level": "task", "title": "Store card", "story_points": 8},
    ],
    "risks": [{"title": "Stripe review delay", "category": "Vendor", "likelihood": 9, "impact": 4,
               "mitigation": "Apply early"}],
}


class _Fake:
    """Spec extraction gets requirements; anything else gets the plan."""

    def __init__(self):
        self.prompts = []

    def analyze(self, prompt):
        self.prompts.append(prompt)
        if "extracting the REQUIREMENTS" in prompt:
            return AnalyzerResult(model="fake", data={"requirements": [
                {"key": "US-001", "title": "One click", "statement": "Shoppers pay in one click",
                 "kind": "user_story", "source_excerpt": "one click"},
                {"key": "US-002", "title": "Saved cards", "statement": "Cards are saved",
                 "kind": "user_story", "source_excerpt": "saved"},
            ]})
        return AnalyzerResult(model="fake", data=PLAN)


def _setup(as_role, world, db, monkeypatch):
    inline = lambda fn, *a: fn(db, *a)  # noqa: E731
    monkeypatch.setattr(doc_routes, "run_in_session", inline)
    monkeypatch.setattr(plan_routes, "run_in_session", inline)
    fake = _Fake()
    monkeypatch.setattr(analyzers, "get_analyzer", lambda *a, **k: fake)
    pid = world["project"]
    vp = as_role("vp_product")
    vp.put(f"/api/projects/{pid}/brief", json={
        "brief": "One-click checkout", "planned_start": "2026-11-09",
        "planned_end": "2027-01-31", "sprint_length_days": 14, "planned_velocity": 10})
    return pid, vp, fake


def _approve_prd(vp, pid):
    prd = next(d for d in vp.get(f"/api/projects/{pid}/docs").json() if d["kind"] == "prd")
    vp.put(f"/api/project-docs/{prd['id']}/content",
           json={"markdown": "# PRD\n### US-001 - One click (Priority: P1)", "base_rev": 0})
    assert vp.post(f"/api/project-docs/{prd['id']}/approve", json={}).status_code == 200


def test_generation_needs_an_approved_prd_or_srs(as_role, world, db, monkeypatch):
    pid, vp, _ = _setup(as_role, world, db, monkeypatch)
    plan = vp.get(f"/api/projects/{pid}/plan").json()
    assert plan["status"] == "none" and "PRD or the SRS" in plan["gate_reason"]
    assert vp.post(f"/api/projects/{pid}/plan/generate", json={}).status_code == 400
    assert as_role("developer").post(f"/api/projects/{pid}/plan/generate", json={}).status_code == 403


def test_generate_normalizes_and_schedules(as_role, world, db, monkeypatch):
    pid, vp, fake = _setup(as_role, world, db, monkeypatch)
    _approve_prd(vp, pid)
    r = vp.post(f"/api/projects/{pid}/plan/generate", json={"instructions": "Card first"})
    assert r.status_code == 202
    prompt = fake.prompts[-1]
    assert "One-click checkout" in prompt and "US-001 · One click" in prompt
    assert "Card first" in prompt and "1, 2, 3, 5, 8, 13" in prompt   # default deck

    plan = vp.get(f"/api/projects/{pid}/plan").json()
    assert plan["status"] == "ready" and plan["default_deck"] and not plan["stale"]
    nodes = {n["id"]: n for n in plan["draft"]["nodes"]}
    assert nodes["s1"]["requirement_keys"] == ["US-001"]           # invented key dropped
    assert nodes["s1"]["story_points"] == 3                         # snapped to the deck (tie → lower)
    assert nodes["e2"]["milestone"] == "M2"                         # unknown → last milestone
    assert nodes["e1"]["issue_type"] == "Epic" and nodes["s1"]["issue_type"] == "Story"
    assert plan["draft"]["milestones"][0]["deliverables"][0]["requirement_keys"] == ["US-001"]
    risk = plan["draft"]["risks"][0]
    assert risk["likelihood"] == 5 and risk["category"] == "vendor"
    assert plan["coverage"]["covered"] == 1 and plan["coverage"]["uncovered"][0]["key"] == "US-002"
    assert [s["node_ids"] for s in plan["schedule"]["sprints"]] == [["s1"], ["s2"]]
    assert plan["documents"] == [{"kind": "prd", "title": "Product Requirements Document (PRD)",
                                  "approved_version": 1}]

    # The schedule follows the planning window: a higher velocity packs one sprint.
    vp.put(f"/api/projects/{pid}/brief", json={"planned_velocity": 20})
    plan = vp.get(f"/api/projects/{pid}/plan").json()
    assert len(plan["schedule"]["sprints"]) == 1

    # Edits are re-validated.
    draft = plan["draft"]
    draft["nodes"] = [n for n in draft["nodes"] if n["id"] != "s2"]
    draft["nodes"][1]["requirement_keys"] = ["US-001", "US-002", "NOPE-1"]
    r = vp.put(f"/api/projects/{pid}/plan/draft", json=draft)
    assert r.status_code == 200
    plan = r.json()
    assert plan["coverage"]["covered"] == 2
    assert {n["id"] for n in plan["draft"]["nodes"]} == {"e1", "s1", "e2"}


def test_accept_creates_the_work(as_role, world, db, monkeypatch):
    pid, vp, _ = _setup(as_role, world, db, monkeypatch)
    _approve_prd(vp, pid)
    vp.post(f"/api/projects/{pid}/plan/generate", json={})
    assert vp.post(f"/api/projects/{pid}/plan/accept").status_code == 403  # VP can't plan sprints
    pm = as_role("project_manager")
    r = pm.post(f"/api/projects/{pid}/plan/accept")
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["status"] == "accepted" and plan["accepted_by"] == "project_manager@t.dev"

    sprints = db.query(Sprint).filter_by(project_id=pid).order_by(Sprint.start_date).all()
    assert [(s.name, s.state, s.source) for s in sprints] == [
        ("Sprint 1", "future", "local"), ("Sprint 2", "future", "local")]
    assert sprints[0].start_date == date(2026, 11, 9)
    ms = {m.name: m for m in db.query(Milestone).filter_by(project_id=pid)}
    assert ms["MVP"].target_date == date(2026, 11, 22) and ms["Launch"].target_date == date(2026, 12, 6)

    tasks = {t.title: t for t in db.query(Task).filter_by(project_id=pid)}
    assert tasks["Checkout"].sprint_id is None and tasks["Checkout"].issue_type == "Epic"
    pay = tasks["Pay button"]
    assert pay.parent_id == tasks["Checkout"].id and pay.sprint_id == sprints[0].id
    assert pay.milestone_id == ms["MVP"].id and pay.estimate_source == "ai"
    assert tasks["Store card"].sprint_id == sprints[1].id
    links = db.query(RequirementTask).filter_by(task_id=pay.id).all()
    assert len(links) == 1 and links[0].origin == "ai" and links[0].requirement.key == "US-001"

    d = db.query(Deliverable).filter_by(project_id=pid, name="One-click checkout").one()
    assert d.source == "plan" and d.status == "planned" and d.milestone_id == ms["MVP"].id
    assert d.due_date == date(2026, 11, 22) and d.linked_task_keys == [f"#{pay.id}"]
    risk = db.query(Risk).filter_by(project_id=pid).one()
    assert risk.key == "RISK-001" and risk.source == "plan" and risk.likelihood == 5

    assert pm.post(f"/api/projects/{pid}/plan/accept").status_code == 409
    assert vp.post(f"/api/projects/{pid}/plan/generate", json={}).status_code == 409
    assert vp.put(f"/api/projects/{pid}/plan/draft", json=plan["draft"]).status_code == 409


def test_reapproving_a_document_marks_the_plan_stale(as_role, world, db, monkeypatch):
    pid, vp, _ = _setup(as_role, world, db, monkeypatch)
    _approve_prd(vp, pid)
    vp.post(f"/api/projects/{pid}/plan/generate", json={})
    prd = next(d for d in vp.get(f"/api/projects/{pid}/docs").json() if d["kind"] == "prd")
    vp.put(f"/api/project-docs/{prd['id']}/content",
           json={"markdown": "# PRD v2\n### US-001 - One click", "base_rev": prd["rev"]})
    vp.post(f"/api/project-docs/{prd['id']}/approve", json={})
    assert vp.get(f"/api/projects/{pid}/plan").json()["stale"]


# -------------------------------------------------------------- risk register

def test_risk_register(as_role, world):
    pid = world["project"]
    tl = as_role("tech_lead")
    url = f"/api/projects/{pid}/risks"
    assert as_role("developer").post(url, json={"title": "x"}).status_code == 403
    low = tl.post(url, json={"title": "Small", "likelihood": 1, "impact": 2}).json()
    high = tl.post(url, json={"title": "Big", "likelihood": 4, "impact": 5, "category": "technical",
                              "owner_member_id": world["member"]["developer"]}).json()
    assert low["key"] == "RISK-001" and high["key"] == "RISK-002" and high["score"] == 20
    assert high["owner_name"] == "Developer"
    assert tl.post(url, json={"title": "x", "owner_member_id": world["member"]["outsider"]}
                   ).status_code == 400
    assert tl.post(url, json={"title": "x", "category": "weather"}).status_code == 400
    assert [r["key"] for r in tl.get(url).json()] == ["RISK-002", "RISK-001"]

    r = tl.patch(f"/api/risks/{high['id']}", json={"status": "closed", "mitigation": "Spike"})
    assert r.json()["status"] == "closed" and r.json()["mitigation"] == "Spike"
    assert [r["key"] for r in as_role("developer").get(url).json()] == ["RISK-001", "RISK-002"]
    assert tl.delete(f"/api/risks/{low['id']}").status_code == 204
    assert len(tl.get(url).json()) == 1
