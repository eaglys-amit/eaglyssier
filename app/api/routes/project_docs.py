"""Project brief and lifecycle documents: edit, AI drafts, review and approval."""
from __future__ import annotations

import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.authz import Access, get_access
from app.api.deps import get_or_404, run_in_session
from app.db import get_db
from app.models import Project, ProjectDoc, ProjectDocRevision
from app.schemas.project_doc import (
    BriefIn,
    BriefOut,
    DocApproveIn,
    DocContentIn,
    DocDraftIn,
    ProjectDocDetail,
    ProjectDocOut,
    ProjectDocRevisionDetail,
    ProjectDocRevisionOut,
)
from app.services import project_docs as svc
from app.services.project_doc_templates import BY_KIND

router = APIRouter()


def _out(doc: ProjectDoc) -> dict:
    t = BY_KIND[doc.kind]
    rev = doc.approved_revision
    return dict(
        id=doc.id, kind=doc.kind, title=doc.title, purpose=t.purpose,
        depends_on=list(t.depends_on), status=doc.status,
        has_content=not svc.is_outline(doc), unapproved_changes=svc.has_unapproved_changes(doc),
        approved_version=rev.version if rev else None,
        approved_at=rev.created_at if rev else None,
        approved_by=rev.created_by if rev else None,
        rev=doc.rev, gen_status=doc.gen_status, gen_error=doc.gen_error, gen_model=doc.gen_model,
        generated_at=doc.generated_at, edited_at=doc.edited_at, updated_at=doc.updated_at,
    )


def _detail(db: Session, doc: ProjectDoc) -> ProjectDocDetail:
    revisions = db.execute(
        select(ProjectDocRevision).where(ProjectDocRevision.doc_id == doc.id)
        .order_by(ProjectDocRevision.version.desc())
    ).scalars().all()
    return ProjectDocDetail(
        **_out(doc), markdown=doc.markdown,
        revisions=[ProjectDocRevisionOut(version=r.version, kind=r.kind, note=r.note,
                                         created_by=r.created_by, created_at=r.created_at)
                   for r in revisions],
    )


def _brief(project: Project) -> BriefOut:
    return BriefOut(brief=project.brief, planned_start=project.planned_start,
                    planned_end=project.planned_end, sprint_length_days=project.sprint_length_days,
                    planned_velocity=project.planned_velocity)


@router.get("/projects/{project_id}/brief", response_model=BriefOut)
def get_brief(project_id: int, db: Session = Depends(get_db)):
    return _brief(get_or_404(db, Project, project_id))


@router.put("/projects/{project_id}/brief", response_model=BriefOut)
def put_brief(project_id: int, body: BriefIn, db: Session = Depends(get_db)):
    project = get_or_404(db, Project, project_id)
    svc.update_brief(db, project, body)
    return _brief(project)


@router.get("/projects/{project_id}/docs", response_model=list[ProjectDocOut])
def list_docs(project_id: int, db: Session = Depends(get_db)):
    get_or_404(db, Project, project_id)
    return [ProjectDocOut(**_out(d)) for d in svc.ensure_doc_set(db, project_id)]


@router.post("/projects/{project_id}/docs/draft-all", response_model=list[ProjectDocOut],
             status_code=202)
def draft_all(project_id: int, background: BackgroundTasks, db: Session = Depends(get_db),
              access: Access = Depends(get_access)):
    """Draft every still-unwritten document, in lifecycle order."""
    get_or_404(db, Project, project_id)
    ids = svc.queue_missing(db, project_id)
    if not ids:
        raise HTTPException(409, "Every document already has content (or is being drafted).")
    background.add_task(run_in_session, svc.draft_queue, ids, access.user.email)
    return [ProjectDocOut(**_out(d)) for d in svc.ensure_doc_set(db, project_id)]


@router.get("/project-docs/{project_doc_id}", response_model=ProjectDocDetail)
def get_doc(project_doc_id: int, db: Session = Depends(get_db)):
    return _detail(db, svc.get_doc_or_404(db, project_doc_id))


@router.put("/project-docs/{project_doc_id}/content", response_model=ProjectDocDetail)
def save_content(project_doc_id: int, body: DocContentIn, db: Session = Depends(get_db)):
    doc = svc.get_doc_or_404(db, project_doc_id)
    svc.save_markdown(db, doc, body.markdown, body.base_rev)
    return _detail(db, doc)


@router.post("/project-docs/{project_doc_id}/draft", response_model=ProjectDocDetail,
             status_code=202)
def draft(project_doc_id: int, body: DocDraftIn, background: BackgroundTasks,
          db: Session = Depends(get_db), access: Access = Depends(get_access)):
    """Replace the working copy with an AI draft (the previous text stays in revisions if approved)."""
    doc = svc.get_doc_or_404(db, project_doc_id)
    if not svc.claim_draft(db, doc):
        raise HTTPException(409, "This document is already being drafted.")
    background.add_task(run_in_session, svc.draft_doc, doc.id, body.instructions,
                        body.reference_file_ids, access.user.email)
    return _detail(db, doc)


@router.post("/project-docs/{project_doc_id}/submit", response_model=ProjectDocDetail)
def submit(project_doc_id: int, db: Session = Depends(get_db)):
    doc = svc.get_doc_or_404(db, project_doc_id)
    svc.submit_for_review(db, doc)
    return _detail(db, doc)


@router.post("/project-docs/{project_doc_id}/approve", response_model=ProjectDocDetail)
def approve(project_doc_id: int, body: DocApproveIn, db: Session = Depends(get_db),
            access: Access = Depends(get_access)):
    doc = svc.get_doc_or_404(db, project_doc_id)
    svc.approve(db, doc, access.user.email, body.note)
    return _detail(db, doc)


@router.get("/project-docs/{project_doc_id}/revisions/{version}",
            response_model=ProjectDocRevisionDetail)
def get_revision(project_doc_id: int, version: int, db: Session = Depends(get_db)):
    rev = db.execute(
        select(ProjectDocRevision).where(ProjectDocRevision.doc_id == project_doc_id,
                                         ProjectDocRevision.version == version)
    ).scalar_one_or_none()
    if rev is None:
        raise HTTPException(404, "Revision not found")
    return ProjectDocRevisionDetail(version=rev.version, kind=rev.kind, note=rev.note,
                                    created_by=rev.created_by, created_at=rev.created_at,
                                    markdown=rev.markdown)


@router.get("/project-docs/{project_doc_id}/download")
def download(project_doc_id: int, db: Session = Depends(get_db)):
    doc = svc.get_doc_or_404(db, project_doc_id)
    name = re.sub(r"[^A-Za-z0-9]+", "-", f"{doc.project.key or doc.project.name}-{doc.kind}").strip("-")
    return Response(doc.markdown, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name.lower()}.md"'})
