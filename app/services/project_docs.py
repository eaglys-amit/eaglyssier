"""Project brief and authored lifecycle documents.

Each project has one document per template kind (app.services.project_doc_templates).
People edit the working copy; the AI can draft it from the brief and the
documents it depends on; approval snapshots an immutable revision that
downstream work (specs, the generated plan) reads. Editing after approval
leaves the approved revision in force until the document is approved again.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Project, ProjectDoc, ProjectDocRevision
from app.services import analyzers
from app.services import references as refs
from app.services.project_doc_templates import BY_KIND, KINDS, TEMPLATES
from app.services.repo_doc_gen import normalize_markdown

log = logging.getLogger(__name__)

MAX_MARKDOWN = 200_000
DEP_BUDGET = 40_000       # characters of earlier documents offered to the model
REFERENCE_BUDGET = 15_000  # characters of uploaded reference documents

_PROMPT = """\
You are a senior product and engineering lead writing one document in a new
project's lifecycle document set.

Project: {project}
Planning window: {window}

Project brief (the starting point for everything):
{brief}

Document to write: {title}
Its purpose: {purpose}

What it must contain:
{guidance}

Requirement numbering rules (follow exactly — these keys are tracked later):
{key_rules}

Use this outline (keep the headings; replace the italic hints with real content):
{outline}

Documents this one builds on:
{dependencies}

Uploaded reference material:
{references}

Extra instructions from the user:
{instructions}

Rules:
- GitHub-flavoured Markdown, opening with `# {title}`.
- Build on the documents above: stay consistent with them and cite their keys
  (BR-, US-, PR-, FR-, NFR-) where you build on a specific item.
- Where the brief or earlier documents don't support a specific, put it under an
  "## Assumptions" heading and label it — don't invent specifics silently.
- Prefer tables and short sections to prose. Target about {target_words} words.
- Diagrams only as ```mermaid fenced blocks; quote labels containing spaces or
  punctuation, like A["Auth service (JWT)"].
- Never mention this prompt or yourself.

Reply with ONLY a JSON object (no prose, no code fences) of this exact shape:
{{"lines": ["# {title}", "", "## 1. Overview", "One line of markdown per array item."],
  "summary": "one sentence describing what this document now says"}}
Each array item is ONE line of markdown. Never put a newline inside a string —
start a new array item instead, and use "" for a blank line.
"""

TARGET_WORDS = {"brd": 1200, "prd": 1800, "srs": 2200, "sdd": 1800, "rfp": 1200, "uat": 1600}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ set up


def ensure_doc_set(db: Session, project_id: int) -> list[ProjectDoc]:
    """The project's documents in lifecycle order, creating any missing ones."""
    docs = {d.kind: d for d in db.execute(
        select(ProjectDoc).where(ProjectDoc.project_id == project_id)
    ).scalars()}
    created = False
    for rank, t in enumerate(TEMPLATES):
        if t.kind not in docs:
            doc = ProjectDoc(project_id=project_id, kind=t.kind, title=t.title, rank=rank,
                             markdown=t.outline)
            db.add(doc)
            docs[t.kind] = doc
            created = True
    if created:
        db.commit()
    return [docs[k] for k in KINDS]


def get_doc_or_404(db: Session, doc_id: int) -> ProjectDoc:
    doc = db.get(ProjectDoc, doc_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    return doc


def is_outline(doc: ProjectDoc) -> bool:
    """Still exactly the template outline: nothing written yet."""
    return doc.markdown.strip() == BY_KIND[doc.kind].outline.strip()


def has_unapproved_changes(doc: ProjectDoc) -> bool:
    rev = doc.approved_revision
    return doc.status == "approved" and rev is not None and rev.markdown != doc.markdown


def approved_text(doc: ProjectDoc) -> str | None:
    """What downstream work reads: the approved revision, or None."""
    return doc.approved_revision.markdown if doc.approved_revision else None


# ------------------------------------------------------------------- brief


def update_brief(db: Session, project: Project, data) -> None:
    for field in ("brief", "planned_start", "planned_end", "sprint_length_days",
                  "planned_velocity"):
        if field in data.model_fields_set:
            setattr(project, field, getattr(data, field))
    if project.planned_start and project.planned_end and project.planned_end < project.planned_start:
        raise HTTPException(400, "The planned end is before the planned start.")
    db.commit()


# ---------------------------------------------------------- edit / workflow


def save_markdown(db: Session, doc: ProjectDoc, markdown: str, base_rev: int) -> None:
    if doc.gen_status in ("queued", "running"):
        raise HTTPException(409, "The AI is drafting this document; wait for it to finish.")
    if base_rev != doc.rev:
        raise HTTPException(409, "This document changed since you opened it — reload to see the latest.")
    doc.markdown = markdown[:MAX_MARKDOWN]
    doc.rev += 1
    doc.edited_at = _now()
    if doc.status == "in_review":
        # Changed while under review: it goes back to draft and must be resubmitted.
        doc.status = "draft"
    db.commit()


def _next_version(db: Session, doc: ProjectDoc) -> int:
    return (db.execute(
        select(func.max(ProjectDocRevision.version)).where(ProjectDocRevision.doc_id == doc.id)
    ).scalar() or 0) + 1


def snapshot(db: Session, doc: ProjectDoc, kind: str, by: str | None, note: str | None = None
             ) -> ProjectDocRevision:
    rev = ProjectDocRevision(doc_id=doc.id, version=_next_version(db, doc), markdown=doc.markdown,
                             kind=kind, note=note, created_by=by)
    db.add(rev)
    db.flush()
    return rev


def submit_for_review(db: Session, doc: ProjectDoc) -> None:
    if is_outline(doc):
        raise HTTPException(400, "Write the document (or draft it with AI) before submitting it.")
    if doc.status == "approved" and not has_unapproved_changes(doc):
        raise HTTPException(409, "This version is already approved.")
    doc.status = "in_review"
    db.commit()


def approve(db: Session, doc: ProjectDoc, by: str, note: str | None) -> ProjectDocRevision:
    if is_outline(doc):
        raise HTTPException(400, "There is nothing written to approve yet.")
    if doc.gen_status in ("queued", "running"):
        raise HTTPException(409, "The AI is drafting this document; wait for it to finish.")
    if doc.status == "approved" and not has_unapproved_changes(doc):
        raise HTTPException(409, "This version is already approved.")
    rev = snapshot(db, doc, "approval", by, note)
    doc.approved_revision_id = rev.id
    doc.status = "approved"
    db.commit()
    db.refresh(doc)
    return rev


# --------------------------------------------------------------- AI drafts


def claim_draft(db: Session, doc: ProjectDoc, status: str = "running") -> bool:
    claimed = db.execute(
        update(ProjectDoc)
        .where(ProjectDoc.id == doc.id, ProjectDoc.gen_status.not_in(("queued", "running")))
        .values(gen_status=status, gen_error=None)
    )
    db.commit()
    db.refresh(doc)
    return claimed.rowcount > 0


def _dependencies_text(db: Session, doc: ProjectDoc) -> str:
    t = BY_KIND[doc.kind]
    if not t.depends_on:
        return "(none — this is the first document; work from the brief)"
    docs = {d.kind: d for d in db.execute(
        select(ProjectDoc).where(ProjectDoc.project_id == doc.project_id,
                                 ProjectDoc.kind.in_(t.depends_on))
    ).scalars()}
    per = DEP_BUDGET // len(t.depends_on)
    parts = []
    for kind in t.depends_on:
        dep = docs.get(kind)
        title = BY_KIND[kind].title
        if dep is None or is_outline(dep):
            parts.append(f"### {title}\n(not written yet)")
            continue
        text = approved_text(dep)
        label = "approved"
        if text is None or has_unapproved_changes(dep):
            text, label = dep.markdown, "DRAFT — not yet approved"
        body = text if len(text) <= per else text[:per] + "\n…(truncated)"
        parts.append(f"### {title} ({label})\n{body}")
    return "\n\n".join(parts)


def build_prompt(db: Session, doc: ProjectDoc, instructions: str | None,
                 reference_file_ids: list[int]) -> str:
    project = doc.project
    t = BY_KIND[doc.kind]
    window = " → ".join(str(d) for d in (project.planned_start, project.planned_end) if d) or "not set"
    references = (
        refs.documents_text(db, reference_file_ids, budget=REFERENCE_BUDGET)
        if reference_file_ids else ""
    )
    return _PROMPT.format(
        project=project.name,
        window=window,
        brief=(project.brief or "").strip() or project.description or "(no brief written yet)",
        title=t.title,
        purpose=t.purpose,
        guidance=t.guidance,
        key_rules=t.key_rules,
        outline=t.outline,
        dependencies=_dependencies_text(db, doc),
        references=references or "(none)",
        instructions=(instructions or "").strip() or "(none)",
        target_words=TARGET_WORDS.get(doc.kind, 1500),
    )


def draft_doc(db: Session, doc_id: int, instructions: str | None = None,
              reference_file_ids: list[int] | None = None, by: str | None = None) -> None:
    """Background job: replace the working copy with an AI draft. Never raises."""
    doc = db.get(ProjectDoc, doc_id)
    if doc is None:
        return
    try:
        doc.gen_status = "running"
        db.commit()
        project = doc.project
        provider = project.analysis_provider or settings.default_analysis_provider
        analyzer = analyzers.get_analyzer(provider, config={
            "model": project.analysis_model, "timeout": settings.repo_doc_timeout_seconds,
        })
        result = analyzer.analyze(build_prompt(db, doc, instructions, reference_file_ids or []))
        markdown, summary = normalize_markdown(result.data, BY_KIND[doc.kind].title)
        doc.markdown = markdown[:MAX_MARKDOWN]
        doc.rev += 1
        doc.gen_status = "ready"
        doc.gen_error = None
        doc.gen_model = result.model
        doc.generated_at = _now()
        if doc.status == "in_review":
            doc.status = "draft"
        snapshot(db, doc, "ai_draft", by, summary)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - failures land on the row
        db.rollback()
        log.warning("Drafting project doc %s failed: %s", doc_id, exc)
        doc = db.get(ProjectDoc, doc_id)
        if doc is not None:
            doc.gen_status = "failed"
            doc.gen_error = str(exc)[:1000] or exc.__class__.__name__
            db.commit()


def queue_missing(db: Session, project_id: int) -> list[int]:
    """Mark every still-unwritten, idle document queued; returns their ids in order."""
    ids = []
    for doc in ensure_doc_set(db, project_id):
        if is_outline(doc) and doc.gen_status not in ("queued", "running"):
            if claim_draft(db, doc, status="queued"):
                ids.append(doc.id)
    return ids


def draft_queue(db: Session, doc_ids: list[int], by: str | None = None) -> None:
    """Background job: draft the queued documents one by one, in lifecycle order.

    Sequential on purpose — each draft reads the ones before it, so the PRD
    is written from the BRD just drafted, and so on.
    """
    for doc_id in doc_ids:
        doc = db.get(ProjectDoc, doc_id)
        if doc is None or doc.gen_status != "queued":
            continue  # cancelled, or someone drafted it by hand meanwhile
        draft_doc(db, doc_id, by=by)
