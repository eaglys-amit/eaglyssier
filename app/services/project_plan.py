"""Plan a new project from its approved documents.

One LLM call drafts the milestones (each with the deliverables it promises),
the epic/story tree with estimates and requirement keys, and a risk register.
The schedule is NOT the model's: :func:`schedule` lays the stories into
sprints from the planning window and velocity, deterministically, and runs on
every read — so editing the velocity, dates or the draft re-plans at once.

Nothing touches the board until :func:`accept_plan`, which creates the
sprints, milestones, tasks (with requirement links), planned deliverables and
risks in one transaction. As with breakdowns, :func:`normalize_draft` is the
trust boundary for both the model's output and the user's edits.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    Deliverable,
    Milestone,
    Project,
    ProjectDoc,
    ProjectMember,
    ProjectPlan,
    Risk,
    Sprint,
)
from app.services import analyzers
from app.services import breakdown as bd
from app.services import scale as scale_svc
from app.services import specs as specs_svc
from app.services import tasks as tasks_svc
from app.services.project_doc_templates import BY_KIND, SPEC_KINDS

log = logging.getLogger(__name__)

# Used when the project has no story-point scale yet (a new project usually doesn't).
DEFAULT_DECK = [1, 2, 3, 5, 8, 13]
DEFAULT_SPLIT = [13]
POINTS_PER_BUILDER = 8  # assumed sprint velocity per developer / tech lead
MAX_MILESTONES = 12
MAX_RISKS = 30
MAX_DELIVERABLES = 12
RISK_CATEGORIES = ("schedule", "technical", "scope", "resource", "security", "compliance",
                   "vendor", "business")
# Documents in the order they matter for planning, when the budget runs short.
DOC_PRIORITY = ("srs", "prd", "sdd", "brd", "uat", "rfp")

_PROMPT = """\
You are a delivery lead planning a new software project from its approved
lifecycle documents. Produce the delivery plan: milestones, the epics and
stories that build them, and the risks.

Project: {project}
Brief:
{brief}

Planning window: {window}
Sprint length: {sprint_days} days · expected velocity: {velocity} points per sprint
(about {capacity} points fit in the window)

Story-point scale (points · time band · risk · note):
{scale}

Approved documents:
{documents}

Tracked requirements (key · title · statement):
{requirements}

Extra instructions from the user:
{instructions}

Rules:
- milestones: 2–6 sequential, demonstrable releases (e.g. foundation, MVP,
  beta, launch), in delivery order, keys "M1", "M2", … Each lists its
  deliverables: tangible outputs a stakeholder can see or sign off (a working
  feature, an integration, a migration, a report, a trained team), each with
  the requirement keys it delivers.
- nodes: epics (level "epic", issue_type "Epic", "milestone": the key of the
  milestone it belongs to) and their stories (level "task", issue_type
  "Story", parent = the epic id). List epics in build order and each epic's
  stories in dependency order — the schedule fills sprints in this order.
- Estimate every story using ONLY these values: {deck}. Epics carry no points.
  Any story you would estimate at {split} must be split instead.
- Tag requirement_keys on stories (and deliverables, risks) using only keys
  from the list above; every requirement should be covered by some story.
- Ground everything in the documents; don't invent scope they don't support.
  Include the unglamorous work: environments, CI/CD, data migration, security
  review, UAT support, launch.
- risks: 5–12 specific delivery risks grounded in the documents, category one
  of {categories}; likelihood and impact 1 (low) – 5 (high); a concrete
  mitigation each.

Reply with ONLY a JSON object (no prose, no code fences) of this exact shape:
{{"milestones": [{{"key": "M1", "name": "...", "goal": "one sentence",
    "deliverables": [{{"name": "...", "description": "...", "requirement_keys": ["FR-001"]}}]}}],
  "nodes": [
    {{"id": "e1", "parent": null, "level": "epic", "milestone": "M1", "title": "...",
      "description": "...", "issue_type": "Epic", "story_points": null, "priority": "high",
      "requirement_keys": []}},
    {{"id": "s1", "parent": "e1", "level": "task", "title": "...", "description": "...",
      "acceptance_criteria": "Given … When … Then …", "issue_type": "Story",
      "story_points": 3, "priority": "high", "rationale": "why this estimate",
      "requirement_keys": ["FR-001"]}}],
  "risks": [{{"title": "...", "description": "...", "category": "technical",
    "likelihood": 3, "impact": 4, "mitigation": "...", "requirement_keys": []}}]}}
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ inputs


def get_plan(db: Session, project_id: int) -> ProjectPlan:
    plan = db.execute(
        select(ProjectPlan).where(ProjectPlan.project_id == project_id)
    ).scalar_one_or_none()
    if plan is None:
        plan = ProjectPlan(project_id=project_id)
        db.add(plan)
        db.commit()
        db.refresh(plan)
    return plan


def approved_docs(db: Session, project_id: int) -> list[ProjectDoc]:
    """The project's approved documents, in planning priority order."""
    docs = db.execute(
        select(ProjectDoc).where(ProjectDoc.project_id == project_id,
                                 ProjectDoc.approved_revision_id.is_not(None))
    ).scalars().all()
    rank = {k: i for i, k in enumerate(DOC_PRIORITY)}
    return sorted(docs, key=lambda d: rank.get(d.kind, len(rank)))


def gate_reason(docs: list[ProjectDoc]) -> str | None:
    """Why a plan can't be generated yet, or None."""
    if not any(d.kind in ("prd", "srs") for d in docs):
        return "Approve the PRD or the SRS first — the plan is built from approved requirements."
    return None


def source_versions(docs: list[ProjectDoc]) -> dict[str, int]:
    return {d.kind: d.approved_revision.version for d in docs}


def plan_requirements(db: Session, docs: list[ProjectDoc]):
    return specs_svc.requirements_for_sources(
        db, doc_ids=[d.id for d in docs if d.kind in SPEC_KINDS]
    )


def deck_for(db: Session, project_id: int) -> tuple[list[float], list[float], bool]:
    """(deck, must-split values, is_default) — the project's scale or a Fibonacci default."""
    deck = scale_svc.build_deck(db, project_id)
    if deck.points:
        return list(deck.points), list(deck.needs_breakdown), False
    return list(DEFAULT_DECK), list(DEFAULT_SPLIT), True


def next_monday(today: date | None = None) -> date:
    today = today or date.today()
    return today + timedelta(days=(7 - today.weekday()) % 7 or 7)


def plan_settings(db: Session, project: Project) -> dict:
    """The planning window and velocity, defaulted where the brief leaves them blank."""
    velocity = project.planned_velocity
    assumed = velocity is None
    if assumed:
        roles = db.execute(
            select(ProjectMember.role).where(ProjectMember.project_id == project.id)
        ).scalars().all()
        builders = sum(1 for r in roles if r in ("developer", "tech_lead")) or len(roles) or 1
        velocity = float(builders * POINTS_PER_BUILDER)
    return {
        "start": project.planned_start or next_monday(),
        "start_assumed": project.planned_start is None,
        "end": project.planned_end,
        "sprint_length_days": project.sprint_length_days or 14,
        "velocity": float(velocity),
        "velocity_assumed": assumed,
    }


# ---------------------------------------------------------------- generation


def claim(db: Session, plan: ProjectPlan) -> bool:
    claimed = db.execute(
        update(ProjectPlan)
        .where(ProjectPlan.id == plan.id, ProjectPlan.status.not_in(("running", "accepted")))
        .values(status="running", error=None)
    )
    db.commit()
    db.refresh(plan)
    return claimed.rowcount > 0


def _documents_text(docs: list[ProjectDoc], budget: int) -> str:
    parts = []
    remaining = budget
    for i, doc in enumerate(docs):
        share = remaining // (len(docs) - i)
        text = doc.approved_revision.markdown
        if len(text) > share:
            text = text[:share] + "\n…(truncated)"
        remaining -= len(text)
        parts.append(f"### {BY_KIND[doc.kind].title} — approved v{doc.approved_revision.version}\n{text}")
    return "\n\n".join(parts)


def build_prompt(db: Session, project: Project, docs: list[ProjectDoc], requirements,
                 instructions: str | None) -> str:
    s = plan_settings(db, project)
    deck, split, default_deck = deck_for(db, project.id)
    window = f"{s['start']} → {s['end'] or 'no end date set'}"
    capacity = "an open-ended number of"
    if s["end"]:
        sprints = max(1, ((s["end"] - s["start"]).days + 1) // s["sprint_length_days"])
        capacity = f"{sprints} sprints ≈ {int(sprints * s['velocity'])}"
    return _PROMPT.format(
        project=project.name,
        brief=(project.brief or "").strip() or project.description or "(no brief)",
        window=window,
        sprint_days=s["sprint_length_days"],
        velocity=f"{s['velocity']:g}",
        capacity=capacity,
        scale="(no scale defined — use the Fibonacci values below)" if default_deck
        else bd._scale_lines(db, project.id),
        documents=_documents_text(docs, settings.breakdown_max_prompt_chars),
        requirements="\n".join(
            f"- {r.key} · {r.title} · {r.statement[:200]}" for r in requirements
        ) or "(none extracted yet — leave requirement_keys empty)",
        instructions=(instructions or "").strip() or "(none)",
        deck=", ".join(f"{p:g}" for p in deck),
        split=", ".join(f"{p:g}" for p in split) or "(none)",
        categories=" | ".join(RISK_CATEGORIES),
    )


def generate_plan(db: Session, plan_id: int) -> None:
    """Background job. Never raises — failures land on the row."""
    plan = db.get(ProjectPlan, plan_id)
    if plan is None:
        return
    try:
        project = plan.project
        docs = approved_docs(db, project.id)
        reason = gate_reason(docs)
        if reason:
            raise analyzers.AnalyzerError(reason)
        requirements = plan_requirements(db, docs)
        prompt = build_prompt(db, project, docs, requirements, plan.instructions)
        provider = project.analysis_provider or settings.default_analysis_provider
        analyzer = analyzers.get_analyzer(provider, config={
            "model": project.analysis_model, "timeout": settings.plan_timeout_seconds,
        })
        result = analyzer.analyze(prompt)
        deck, _, _ = deck_for(db, project.id)
        plan.draft = normalize_draft(result.data, deck, {r.key for r in requirements})
        plan.source_revisions = source_versions(docs)
        plan.model = result.model
        plan.generated_at = _now()
        plan.status = "ready"
        plan.error = None
        db.commit()
    except Exception as exc:  # noqa: BLE001 - failures land on the row
        db.rollback()
        log.warning("Project plan %s failed: %s", plan_id, exc)
        plan = db.get(ProjectPlan, plan_id)
        if plan is not None:
            plan.status = "failed"
            plan.error = str(exc)[:1000] or exc.__class__.__name__
            db.commit()


# ------------------------------------------------------------- normalization


def _str(value, limit: int) -> str | None:
    text = str(value or "").strip()
    return text[:limit] or None


def _score(value) -> int:
    try:
        return min(5, max(1, int(round(float(value)))))
    except (TypeError, ValueError):
        return 3


def _filter(keys: list[str], known: set[str]) -> list[str]:
    # Before the specs are extracted there's nothing to check against: keep them.
    return [k for k in keys if k in known] if known else keys


def normalize_draft(raw: object, deck: list[float], known_keys: set[str]) -> dict:
    """Coerce model output (or a user's edited draft) into a safe plan draft."""
    if not isinstance(raw, dict):
        raise analyzers.AnalyzerError("The model returned an unexpected response — try again.")

    milestones: list[dict] = []
    seen: set[str] = set()
    for i, m in enumerate(raw.get("milestones") or []):
        if not isinstance(m, dict) or not _str(m.get("name"), 255):
            continue
        key = re.sub(r"\s+", "", str(m.get("key") or "")).upper()[:16] or f"M{i + 1}"
        while key in seen:
            key = f"{key}_{i}"
        seen.add(key)
        deliverables = []
        for d in (m.get("deliverables") or [])[:MAX_DELIVERABLES]:
            if isinstance(d, dict) and _str(d.get("name"), 512):
                deliverables.append({
                    "name": _str(d.get("name"), 512),
                    "description": _str(d.get("description"), 4000),
                    "requirement_keys": _filter(bd._keys(d.get("requirement_keys")), known_keys),
                })
        milestones.append({"key": key, "name": _str(m.get("name"), 255),
                           "goal": _str(m.get("goal"), 2000), "deliverables": deliverables})
        if len(milestones) >= MAX_MILESTONES:
            break
    if not milestones:
        raise analyzers.AnalyzerError("The plan has no milestones — try again.")

    nodes = bd.normalize_nodes({"nodes": raw.get("nodes") or []}, deck, keep=("milestone",))
    keys = {m["key"] for m in milestones}
    for n in nodes:
        n["requirement_keys"] = _filter(n["requirement_keys"], known_keys)
        if n["parent"] is None:
            # Every top-level item belongs to a milestone; unknown → the last one.
            n["milestone"] = n.get("milestone") if n.get("milestone") in keys else milestones[-1]["key"]
            n["issue_type"] = n["issue_type"] or ("Epic" if n["level"] == "epic" else "Story")
        else:
            n["milestone"] = None  # inherited from its epic
            n["issue_type"] = n["issue_type"] or "Story"

    risks = []
    for r in (raw.get("risks") or [])[:MAX_RISKS]:
        if not isinstance(r, dict) or not _str(r.get("title"), 512):
            continue
        category = str(r.get("category") or "").strip().lower()
        risks.append({
            "title": _str(r.get("title"), 512),
            "description": _str(r.get("description"), 4000),
            "category": category if category in RISK_CATEGORIES else None,
            "likelihood": _score(r.get("likelihood")),
            "impact": _score(r.get("impact")),
            "mitigation": _str(r.get("mitigation"), 4000),
            "requirement_keys": _filter(bd._keys(r.get("requirement_keys")), known_keys),
        })
    return {"milestones": milestones, "nodes": nodes, "risks": risks}


# ---------------------------------------------------------------- scheduling


def milestone_of(nodes: list[dict], fallback: str | None) -> dict[str, str | None]:
    """Each node's milestone key: its top-level ancestor's."""
    by_id = {n["id"]: n for n in nodes}
    out: dict[str, str | None] = {}
    for n in nodes:
        cursor, guard = n, 0
        while cursor.get("parent") in by_id and guard < 10:
            cursor, guard = by_id[cursor["parent"]], guard + 1
        out[n["id"]] = cursor.get("milestone") or fallback
    return out


def schedule(draft: dict, *, start: date, end: date | None, sprint_length_days: int,
             velocity: float) -> dict:
    """Lay the stories into sprints. Pure: same draft and settings, same plan.

    Stories are taken in milestone order, then in the draft's order (epics in
    build order, stories by dependency), and fill each sprint up to the
    velocity; a story bigger than a whole sprint gets one to itself. A
    milestone is due at the end of the sprint holding its last story, and is
    flagged when that falls after the planned end.
    """
    milestones = draft.get("milestones") or []
    nodes = draft.get("nodes") or []
    order = {m["key"]: i for i, m in enumerate(milestones)}
    ms_of = milestone_of(nodes, milestones[-1]["key"] if milestones else None)
    parents = {n["parent"] for n in nodes if n["parent"]}
    leaves = sorted((n for n in nodes if n["id"] not in parents),
                    key=lambda n: order.get(ms_of[n["id"]], len(order)))  # stable

    sprints: list[dict] = []
    node_sprint: dict[str, int] = {}
    for leaf in leaves:
        points = leaf.get("story_points") or 0
        if not sprints or (sprints[-1]["points"] > 0 and sprints[-1]["points"] + points > velocity):
            i = len(sprints)
            s_start = start + timedelta(days=i * sprint_length_days)
            sprints.append({"index": i, "name": f"Sprint {i + 1}", "start": s_start,
                            "end": s_start + timedelta(days=sprint_length_days - 1),
                            "points": 0.0, "node_ids": [], "milestones_due": []})
        sprints[-1]["points"] += points
        sprints[-1]["node_ids"].append(leaf["id"])
        node_sprint[leaf["id"]] = sprints[-1]["index"]
    # Containers span their children.
    for n in nodes:
        if n["id"] in parents:
            kids = [node_sprint[c["id"]] for c in nodes
                    if c["parent"] == n["id"] and c["id"] in node_sprint]
            if kids:
                node_sprint.setdefault(n["id"], min(kids))

    ms_out = []
    previous_end = start + timedelta(days=sprint_length_days - 1)
    for m in milestones:
        idx = [node_sprint[leaf["id"]] for leaf in leaves if ms_of[leaf["id"]] == m["key"]]
        if idx:
            first, last = sprints[min(idx)], sprints[max(idx)]
            m_start, target = first["start"], last["end"]
            last["milestones_due"].append(m["key"])
        else:
            m_start = target = previous_end
        previous_end = target
        ms_out.append({"key": m["key"], "start": m_start, "target": target,
                       "over_end": bool(end and target > end), "stories": len(idx),
                       "points": sum(leaf.get("story_points") or 0 for leaf in leaves
                                     if ms_of[leaf["id"]] == m["key"])})

    finish = sprints[-1]["end"] if sprints else None
    for s in sprints:
        s["points"] = round(s["points"], 1)
    return {
        "sprints": sprints,
        "milestones": ms_out,
        "node_sprint": node_sprint,
        "finish": finish,
        "over_end": bool(end and finish and finish > end),
        "unestimated": sum(1 for leaf in leaves if not leaf.get("story_points")),
        "total_points": round(sum(leaf.get("story_points") or 0 for leaf in leaves), 1),
    }


def schedule_for(db: Session, plan: ProjectPlan) -> tuple[dict, dict] | None:
    """(settings, schedule) for the plan's draft under the current planning window."""
    if not plan.draft:
        return None
    s = plan_settings(db, plan.project)
    return s, schedule(plan.draft, start=s["start"], end=s["end"],
                       sprint_length_days=s["sprint_length_days"], velocity=s["velocity"])


def coverage(draft: dict, requirements) -> dict:
    tagged = {k for n in draft.get("nodes") or [] for k in n.get("requirement_keys") or []}
    uncovered = [r for r in requirements if r.key not in tagged]
    return {"total": len(requirements), "covered": len(requirements) - len(uncovered),
            "uncovered": [{"key": r.key, "title": r.title} for r in uncovered]}


# ------------------------------------------------------------- edit + accept


def save_draft(db: Session, plan: ProjectPlan, data: dict) -> None:
    if plan.status == "accepted":
        raise HTTPException(409, "This plan has been accepted; change the work on the board.")
    if plan.status == "running":
        raise HTTPException(409, "The plan is being generated; wait for it to finish.")
    docs = approved_docs(db, plan.project_id)
    deck, _, _ = deck_for(db, plan.project_id)
    try:
        plan.draft = normalize_draft(data, deck, {r.key for r in plan_requirements(db, docs)})
    except analyzers.AnalyzerError as exc:
        raise HTTPException(400, str(exc)) from exc
    plan.status = "ready"
    db.commit()


def _next_risk_number(db: Session, project_id: int) -> int:
    keys = db.execute(select(Risk.key).where(Risk.project_id == project_id)).scalars().all()
    nums = [int(m.group(1)) for k in keys if (m := re.match(r"^RISK-(\d+)$", k))]
    return max(nums, default=0) + 1


def accept_plan(db: Session, plan: ProjectPlan, by: str | None) -> dict:
    """Create everything the plan describes, in one transaction."""
    if plan.status == "accepted":
        raise HTTPException(409, "This plan has already been accepted.")
    if plan.status != "ready" or not plan.draft:
        raise HTTPException(409, "There is no generated plan to accept.")
    project_id = plan.project_id
    draft = plan.draft
    _, sched = schedule_for(db, plan)
    nodes = draft["nodes"]
    ms_of = milestone_of(nodes, draft["milestones"][-1]["key"])

    sprint_ids: dict[int, int] = {}
    for sp in sched["sprints"]:
        due = [m["name"] for m in draft["milestones"] if m["key"] in sp["milestones_due"]]
        row = Sprint(project_id=project_id, source="local", state="future", name=sp["name"],
                     start_date=sp["start"], end_date=sp["end"],
                     goal=f"Completes: {', '.join(due)}" if due else None)
        db.add(row)
        db.flush()
        sprint_ids[sp["index"]] = row.id

    rank = db.execute(
        select(func.max(Milestone.rank)).where(Milestone.project_id == project_id)
    ).scalar() or 0
    ms_rows: dict[str, Milestone] = {}
    dates = {m["key"]: m for m in sched["milestones"]}
    for m in draft["milestones"]:
        rank += tasks_svc.RANK_STEP
        row = Milestone(project_id=project_id, name=m["name"], description=m.get("goal"),
                        start_date=dates[m["key"]]["start"], target_date=dates[m["key"]]["target"],
                        state="planned", rank=rank)
        db.add(row)
        db.flush()
        ms_rows[m["key"]] = row

    parents = {n["parent"] for n in nodes if n["parent"]}
    created, tagged, id_map = bd.create_tasks_from_nodes(
        db, project_id, bd._topological(nodes, {n["id"] for n in nodes}),
        # Epics stay out of sprints; stories go where the schedule put them.
        sprint_for=lambda n: None if n["id"] in parents
        else sprint_ids.get(sched["node_sprint"].get(n["id"], -1)),
        milestone_for=lambda n: ms_rows[ms_of[n["id"]]].id if ms_of[n["id"]] in ms_rows else None,
    )
    docs = approved_docs(db, project_id)
    specs_svc.link_ai_requirements(db, plan_requirements(db, docs), tagged)

    by_task_id = {t.id: t for t in created}
    tasks_by_node = {nid: by_task_id[tid] for nid, tid in id_map.items()}
    deliverable_ids = []
    for m in draft["milestones"]:
        for d in m["deliverables"]:
            wanted = set(d["requirement_keys"])
            labels = [
                tasks_svc.task_label(tasks_by_node[n["id"]]) for n in nodes
                if n["id"] not in parents and ms_of[n["id"]] == m["key"]
                and wanted & set(n.get("requirement_keys") or [])
            ]
            row = Deliverable(project_id=project_id, name=d["name"], description=d.get("description"),
                              status="planned", source="plan", milestone_id=ms_rows[m["key"]].id,
                              due_date=ms_rows[m["key"]].target_date,
                              requirement_keys=d["requirement_keys"], linked_task_keys=labels)
            db.add(row)
            db.flush()
            deliverable_ids.append(row.id)

    number = _next_risk_number(db, project_id)
    risk_ids = []
    for r in draft["risks"]:
        row = Risk(project_id=project_id, key=f"RISK-{number:03d}", title=r["title"],
                   description=r.get("description"), category=r.get("category"),
                   likelihood=r["likelihood"], impact=r["impact"], mitigation=r.get("mitigation"),
                   source="plan", requirement_keys=r.get("requirement_keys") or [])
        db.add(row)
        db.flush()
        risk_ids.append(row.id)
        number += 1

    plan.created = {
        "sprint_ids": list(sprint_ids.values()),
        "milestone_ids": [m.id for m in ms_rows.values()],
        "task_ids": [t.id for t in created],
        "deliverable_ids": deliverable_ids,
        "risk_ids": risk_ids,
    }
    plan.status = "accepted"
    plan.accepted_at = _now()
    plan.accepted_by = by
    db.commit()
    specs_svc.scan_quietly(db, project_id)
    return plan.created
