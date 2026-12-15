"""Project plan from approved documents (generate, edit, accept) and the risk register."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.authz import Access, get_access
from app.api.deps import get_or_404, run_in_session
from app.db import get_db
from app.models import Member, Project, ProjectMember, Risk
from app.schemas.project_plan import (
    PlanDraft,
    PlanGenerateIn,
    PlanOut,
    PlanSourceDoc,
    RiskIn,
    RiskOut,
    RiskPatch,
)
from app.services import jira_push
from app.services import project_plan as svc
from app.services.project_doc_templates import BY_KIND

router = APIRouter()


def _out(db: Session, project_id: int) -> PlanOut:
    plan = svc.get_plan(db, project_id)
    docs = svc.approved_docs(db, project_id)
    deck, split, default = svc.deck_for(db, project_id)
    current = svc.source_versions(docs)
    scheduled = svc.schedule_for(db, plan)
    push_blocker, push_sprints = jira_push.readiness(db, project_id)
    settings = scheduled[0] if scheduled else svc.plan_settings(db, plan.project)
    return PlanOut(
        status=plan.status, instructions=plan.instructions, error=plan.error, model=plan.model,
        generated_at=plan.generated_at, accepted_at=plan.accepted_at, accepted_by=plan.accepted_by,
        gate_reason=svc.gate_reason(docs),
        documents=[PlanSourceDoc(kind=d.kind, title=BY_KIND[d.kind].title,
                                 approved_version=d.approved_revision.version) for d in docs],
        stale=bool(plan.draft and plan.status != "accepted" and plan.source_revisions is not None
                   and plan.source_revisions != current),
        deck=deck, needs_breakdown=split, default_deck=default,
        settings=settings,
        draft=plan.draft,
        schedule=scheduled[1] if scheduled else None,
        coverage=svc.coverage(plan.draft, svc.plan_requirements(db, docs)) if plan.draft else None,
        created=plan.created,
        push_blocker=push_blocker, push_sprints=push_sprints,
        push_status=plan.push_status, push_log=plan.push_log or [], push_error=plan.push_error,
        pushed_at=plan.pushed_at,
    )


@router.get("/projects/{project_id}/plan", response_model=PlanOut)
def get_plan(project_id: int, db: Session = Depends(get_db)):
    get_or_404(db, Project, project_id)
    return _out(db, project_id)


@router.post("/projects/{project_id}/plan/generate", response_model=PlanOut, status_code=202)
def generate(project_id: int, body: PlanGenerateIn, background: BackgroundTasks,
             db: Session = Depends(get_db)):
    """Draft (or re-draft) the plan from the approved documents."""
    get_or_404(db, Project, project_id)
    plan = svc.get_plan(db, project_id)
    reason = svc.gate_reason(svc.approved_docs(db, project_id))
    if reason:
        raise HTTPException(400, reason)
    if plan.status == "accepted":
        raise HTTPException(409, "This plan has already been accepted; its work is on the board.")
    if not svc.claim(db, plan):
        raise HTTPException(409, "The plan is already being generated.")
    plan.instructions = (body.instructions or "").strip() or None
    db.commit()
    background.add_task(run_in_session, svc.generate_plan, plan.id)
    return _out(db, project_id)


@router.put("/projects/{project_id}/plan/draft", response_model=PlanOut)
def save_draft(project_id: int, body: PlanDraft, db: Session = Depends(get_db)):
    get_or_404(db, Project, project_id)
    svc.save_draft(db, svc.get_plan(db, project_id), body.model_dump())
    return _out(db, project_id)


@router.post("/projects/{project_id}/plan/accept", response_model=PlanOut)
def accept(project_id: int, db: Session = Depends(get_db), access: Access = Depends(get_access)):
    """Create the sprints, milestones, epics and stories, deliverables and risks."""
    get_or_404(db, Project, project_id)
    svc.accept_plan(db, svc.get_plan(db, project_id), access.user.email)
    return _out(db, project_id)


@router.post("/projects/{project_id}/plan/push", response_model=PlanOut, status_code=202)
def push(project_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Create the accepted plan's versions, epics, stories and sprints in Jira (retry-safe)."""
    get_or_404(db, Project, project_id)
    plan = svc.get_plan(db, project_id)
    if not jira_push.claim(db, plan):
        raise HTTPException(409, "The plan is already being pushed to Jira.")
    background.add_task(run_in_session, jira_push.push_plan, plan.id)
    return _out(db, project_id)


# ------------------------------------------------------------- risk register


def _risk_out(r: Risk) -> RiskOut:
    return RiskOut(
        id=r.id, key=r.key, title=r.title, description=r.description, category=r.category,
        likelihood=r.likelihood, impact=r.impact, score=r.likelihood * r.impact,
        owner_member_id=r.owner_member_id, owner_name=r.owner.display_name if r.owner else None,
        mitigation=r.mitigation, status=r.status, source=r.source,
        requirement_keys=r.requirement_keys or [], updated_at=r.updated_at,
    )


def _check_owner(db: Session, project_id: int, member_id: int | None) -> None:
    if member_id is None:
        return
    on_project = db.execute(
        select(ProjectMember.id).where(ProjectMember.project_id == project_id,
                                       ProjectMember.member_id == member_id)
    ).first()
    if not on_project or db.get(Member, member_id) is None:
        raise HTTPException(400, "The owner must be a member of this project.")


def _check_category(category: str | None) -> None:
    if category is not None and category not in svc.RISK_CATEGORIES:
        raise HTTPException(400, f"Category must be one of: {', '.join(svc.RISK_CATEGORIES)}.")


@router.get("/projects/{project_id}/risks", response_model=list[RiskOut])
def list_risks(project_id: int, db: Session = Depends(get_db)):
    get_or_404(db, Project, project_id)
    rows = db.execute(select(Risk).where(Risk.project_id == project_id)).scalars().all()
    closed = ("closed", "accepted")
    rows = sorted(rows, key=lambda r: (r.status in closed, -r.likelihood * r.impact, r.key))
    return [_risk_out(r) for r in rows]


@router.post("/projects/{project_id}/risks", response_model=RiskOut, status_code=201)
def create_risk(project_id: int, body: RiskIn, db: Session = Depends(get_db)):
    get_or_404(db, Project, project_id)
    _check_owner(db, project_id, body.owner_member_id)
    _check_category(body.category)
    risk = Risk(project_id=project_id, key=f"RISK-{svc._next_risk_number(db, project_id):03d}",
                source="manual", requirement_keys=[], **body.model_dump())
    db.add(risk)
    db.commit()
    db.refresh(risk)
    return _risk_out(risk)


@router.patch("/risks/{risk_id}", response_model=RiskOut)
def patch_risk(risk_id: int, body: RiskPatch, db: Session = Depends(get_db)):
    risk = get_or_404(db, Risk, risk_id)
    data = body.model_dump(exclude_unset=True)
    if "owner_member_id" in data:
        _check_owner(db, risk.project_id, data["owner_member_id"])
    if "category" in data:
        _check_category(data["category"])
    for field, value in data.items():
        if field in ("title", "likelihood", "impact", "status") and value is None:
            continue  # not nullable
        setattr(risk, field, value)
    db.commit()
    db.refresh(risk)
    return _risk_out(risk)


@router.delete("/risks/{risk_id}", status_code=204)
def delete_risk(risk_id: int, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, Risk, risk_id))
    db.commit()
