"""Specs and requirements: extraction, versions, status, coverage, task links.

A document spec is created from an uploaded reference file. Extraction (one
LLM call) turns its text into requirements; uploading a revised file runs the
same extraction and then compares the result with the current requirements
(app.services.spec_diff), marking each added, changed, unchanged or removed and
flagging task links whose requirement changed underneath them.

An authored spec is the same thing fed from an approved project document
(BRD/PRD/SRS) instead of a file: each approval is extracted as the next
version, and the spec is read-only here — change the document and re-approve.

Requirement status is derived from the linked tasks on every read — never
stored — so it can't disagree with the board.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import (
    ProjectDoc,
    ReferenceFile,
    Requirement,
    RequirementTask,
    Spec,
    SpecRevision,
    StatusCategory,
    Task,
)
from app.schemas.spec import (
    AcceptanceCriterion,
    Coverage,
    LinkedTask,
    RequirementOut,
    SpecDetail,
    SpecRevisionOut,
    SpecSummary,
    RepoTaskOut,
    RequirementBrief,
    ReviewItem,
    TaskRequirement,
)
from app.services import analyzers
from app.services import references as refs
from app.services import spec_diff
from app.services import tasks as tasks_svc

log = logging.getLogger(__name__)

MAX_REQUIREMENTS = 300
_KINDS = {"functional", "non_functional", "user_story", "constraint"}
_PRIORITIES = {"must", "should", "could"}

_PROMPT = """\
You are extracting the REQUIREMENTS from a software specification so that \
delivery can be tracked against each one. Extract every distinct, testable \
requirement: functional requirements, non-functional requirements (performance, \
security, availability…), user stories, and hard constraints. Do not invent \
requirements; do not merge unrelated ones; skip background, rationale and \
open questions.

For each requirement:
- key: the identifier the document itself uses (e.g. "FR-001", "REQ-12", "4.2", \
"US1"), or null if the document doesn't number it.
- title: a short name (max ~10 words).
- statement: the requirement as one clear sentence ("The system must …").
- kind: functional | non_functional | user_story | constraint
- priority: must | should | could, only if the document states or clearly \
implies it (MUST/SHOULD/MAY, P0/P1…); otherwise null.
- acceptance_criteria: the document's acceptance criteria / scenarios for it, \
as a list of short strings; [] if none are given.
- source_excerpt: the sentence(s) it comes from, copied VERBATIM from the \
document (max ~400 characters). This is used to detect changes between \
versions, so copy exactly; do not paraphrase.

Specification:
{document}

Reply with ONLY a JSON object (no prose, no code fences) of this exact shape:
{{"requirements": [
  {{"key": "FR-001", "title": "...", "statement": "...", "kind": "functional",
    "priority": "must", "acceptance_criteria": ["..."], "source_excerpt": "..."}}
]}}
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def text_hash(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()


# ------------------------------------------------------------------ lookups


def get_spec_or_404(db: Session, spec_id: int) -> Spec:
    spec = db.get(Spec, spec_id)
    if spec is None:
        raise HTTPException(404, "Spec not found")
    return spec


def get_requirement_or_404(db: Session, requirement_id: int) -> Requirement:
    req = db.get(Requirement, requirement_id)
    if req is None:
        raise HTTPException(404, "Requirement not found")
    return req


def _require_editable(spec: Spec) -> None:
    if spec.source == "repo":
        raise HTTPException(
            409, "This spec is synced from its repository; change it there and re-sync."
        )
    if spec.source == "authored":
        raise HTTPException(
            409, "This spec comes from a project document; edit the document and approve it again."
        )


# ---------------------------------------------------------- status/coverage


def requirement_status(req: Requirement, tasks: list[Task]) -> str:
    if req.change_state == "removed":
        return "removed"
    if not tasks:
        return "untraced"
    done = [t.status_category == StatusCategory.done for t in tasks]
    if all(done):
        criteria = req.acceptance_criteria or []
        if criteria and all(c.get("verified") for c in criteria):
            return "verified"
        return "implemented"
    if any(done) or any(t.status_category == StatusCategory.in_progress for t in tasks):
        return "in_progress"
    return "planned"


def coverage_of(rows: list[tuple[Requirement, str, bool]]) -> Coverage:
    """rows: (requirement, status, has a link needing review)."""
    cov = Coverage()
    for req, status, review in rows:
        if status == "removed":
            continue
        cov.total += 1
        cov.linked += status != "untraced"
        cov.implemented += status in ("implemented", "verified")
        cov.verified += status == "verified"
        cov.changed += req.change_state in ("added", "changed")
        cov.needs_review += review
    return cov


def _requirement_rows(spec: Spec) -> list[tuple[Requirement, str, bool]]:
    out = []
    for req in spec.requirements:
        tasks = [link.task for link in req.task_links]
        out.append((req, requirement_status(req, tasks),
                    any(link.needs_review for link in req.task_links)))
    return out


def _load(db: Session, spec_ids: list[int]) -> list[Spec]:
    return list(db.execute(
        select(Spec)
        .where(Spec.id.in_(spec_ids or [-1]))
        .options(
            selectinload(Spec.reference_file),
            selectinload(Spec.repo),
            selectinload(Spec.project_doc),
            selectinload(Spec.requirements)
            .selectinload(Requirement.task_links)
            .selectinload(RequirementTask.task),
        )
    ).scalars().all())


def _summary(spec: Spec, rows) -> dict:
    return dict(
        id=spec.id,
        title=spec.title,
        source=spec.source,
        status=spec.status,
        version=spec.version,
        extract_status=spec.extract_status,
        extract_error=spec.extract_error,
        extract_model=spec.extract_model,
        reference_file_id=spec.reference_file_id,
        filename=(
            spec.reference_file.filename if spec.reference_file
            else spec.project_doc.title if spec.project_doc else spec.path
        ),
        has_pending_version=spec.pending_file_id is not None and spec.version > 0,
        coverage=coverage_of(rows),
        updated_at=spec.updated_at,
        repo_id=spec.repo_id,
        repo_name=spec.repo.name if spec.repo else None,
        path=spec.path,
        ref=spec.ref,
        missing_in_repo=spec.missing_in_repo,
        project_doc_id=spec.project_doc_id,
        project_doc_kind=spec.project_doc.kind if spec.project_doc else None,
    )


def list_specs(db: Session, project_id: int) -> list[SpecSummary]:
    ids = db.execute(
        select(Spec.id).where(Spec.project_id == project_id).order_by(Spec.title)
    ).scalars().all()
    specs = sorted(_load(db, list(ids)), key=lambda s: s.title.lower())
    return [SpecSummary(**_summary(s, _requirement_rows(s))) for s in specs]


def _criteria(raw: list) -> list[AcceptanceCriterion]:
    return [AcceptanceCriterion(**c) for c in raw or [] if isinstance(c, dict) and c.get("text")]


def spec_detail(db: Session, spec_id: int) -> SpecDetail:
    (spec,) = _load(db, [spec_id]) or [None]
    if spec is None:
        raise HTTPException(404, "Spec not found")
    rows = _requirement_rows(spec)
    revisions = db.execute(
        select(SpecRevision).where(SpecRevision.spec_id == spec.id)
        .order_by(SpecRevision.version.desc())
    ).scalars().all()
    return SpecDetail(
        **_summary(spec, rows),
        requirements=[
            RequirementOut(
                id=req.id, key=req.key, key_origin=req.key_origin, title=req.title,
                statement=req.statement, kind=req.kind, priority=req.priority,
                acceptance_criteria=_criteria(req.acceptance_criteria),
                source_excerpt=req.source_excerpt, change_state=req.change_state,
                changed_in_version=req.changed_in_version, status=status,
                ai_check=req.ai_check if isinstance(req.ai_check, dict) else None,
                ai_check_status=req.ai_check_status, ai_check_error=req.ai_check_error,
                tasks=[
                    LinkedTask(
                        task_id=link.task.id, key=tasks_svc.task_label(link.task),
                        title=link.task.title, status=link.task.status,
                        status_category=link.task.status_category.value,
                        origin=link.origin, needs_review=link.needs_review,
                    )
                    for link in sorted(req.task_links, key=lambda lk: lk.task_id)
                ],
            )
            for req, status, _ in rows
        ],
        revisions=[
            SpecRevisionOut(version=r.version, created_at=r.created_at, changes=r.changes or {})
            for r in revisions
        ],
        repo_url=_repo_url(spec),
        plan_markdown=spec.plan_markdown,
        repo_tasks=_repo_tasks_out(db, spec),
    )


def _repo_url(spec: Spec) -> str | None:
    """A browser link to the spec folder on its branch, when the host is known."""
    repo = spec.repo
    if not (repo and repo.url and spec.path and spec.ref):
        return None
    base = repo.url.rstrip("/")
    sep = "/-/tree/" if repo.provider.value == "gitlab" else "/tree/"
    return f"{base}{sep}{spec.ref}/{spec.path}"


def _repo_tasks_out(db: Session, spec: Spec) -> list[RepoTaskOut]:
    lines = spec.repo_tasks or []
    ids = [rt["task_id"] for rt in lines if rt.get("task_id")]
    tasks = {
        t.id: t for t in db.execute(select(Task).where(Task.id.in_(ids or [-1]))).scalars()
    }
    out = []
    for rt in lines:
        task = tasks.get(rt.get("task_id"))
        out.append(RepoTaskOut(
            **{k: rt.get(k) for k in ("key", "text", "done", "story", "match")},
            parallel=bool(rt.get("parallel")),
            requirement_keys=rt.get("requirement_keys") or [],
            task_id=task.id if task else None,
            task_key=tasks_svc.task_label(task) if task else None,
            task_title=task.title if task else None,
            task_status_category=task.status_category.value if task else None,
        ))
    return out


def project_requirements(db: Session, project_id: int) -> list[RequirementBrief]:
    rows = db.execute(
        select(Requirement, Spec.title)
        .join(Spec, Spec.id == Requirement.spec_id)
        .where(Spec.project_id == project_id, Requirement.change_state != "removed")
        .order_by(Spec.title, Requirement.rank, Requirement.id)
    ).all()
    return [
        RequirementBrief(id=r.id, key=r.key, title=r.title, spec_id=r.spec_id,
                         spec_title=title, change_state=r.change_state)
        for r, title in rows
    ]


def task_requirements(db: Session, task_id: int) -> list[TaskRequirement]:
    links = db.execute(
        select(RequirementTask)
        .where(RequirementTask.task_id == task_id)
        .options(
            selectinload(RequirementTask.requirement).selectinload(Requirement.spec),
            selectinload(RequirementTask.requirement)
            .selectinload(Requirement.task_links)
            .selectinload(RequirementTask.task),
        )
    ).scalars().all()
    out = []
    for link in links:
        req = link.requirement
        out.append(TaskRequirement(
            requirement_id=req.id, spec_id=req.spec_id, spec_title=req.spec.title,
            key=req.key, title=req.title,
            status=requirement_status(req, [lk.task for lk in req.task_links]),
            needs_review=link.needs_review, origin=link.origin,
        ))
    return sorted(out, key=lambda r: (r.spec_title, r.key))


# ------------------------------------------------------------ create/version


def create_document_spec(db: Session, project_id: int, file_id: int, title: str | None) -> Spec:
    file = db.get(ReferenceFile, file_id)
    if file is None or file.project_id != project_id:
        raise HTTPException(404, "Document not found in this project")
    if not (file.extracted_text or "").strip():
        raise HTTPException(400, "That document has no extracted text to read requirements from.")
    spec = Spec(
        project_id=project_id,
        title=(title or "").strip() or re.sub(r"\.[A-Za-z0-9]+$", "", file.filename),
        source="document",
        pending_file_id=file.id,
    )
    db.add(spec)
    db.commit()
    db.refresh(spec)
    return spec


def stage_new_version(db: Session, spec: Spec, file: ReferenceFile) -> None:
    _require_editable(spec)
    spec.pending_file_id = file.id
    db.commit()


def claim_extraction(db: Session, spec: Spec) -> bool:
    """Atomically flip to running; False if an extraction is already running."""
    claimed = db.execute(
        update(Spec)
        .where(Spec.id == spec.id, Spec.extract_status != "running")
        .values(extract_status="running", extract_error=None)
    )
    db.commit()
    db.refresh(spec)
    return claimed.rowcount > 0


def _str(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def parse_requirements(data: dict) -> list[spec_diff.Parsed]:
    """Validate the model's JSON; drop malformed items rather than fail."""
    items = data.get("requirements") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise analyzers.AnalyzerError("Model did not return a 'requirements' list.")
    out: list[spec_diff.Parsed] = []
    for it in items[:MAX_REQUIREMENTS]:
        if not isinstance(it, dict):
            continue
        title = _str(it.get("title"), 512)
        statement = _str(it.get("statement"), 4000)
        if not (title or statement):
            continue
        key = spec_diff.normalize_key(it.get("key")) if it.get("key") else None
        kind = it.get("kind") if it.get("kind") in _KINDS else "functional"
        priority = it.get("priority") if it.get("priority") in _PRIORITIES else None
        criteria = it.get("acceptance_criteria")
        out.append(spec_diff.Parsed(
            key=key,
            key_from_document=key is not None,
            title=title or statement[:120],
            statement=statement or title,
            kind=kind,
            priority=priority,
            acceptance_criteria=[
                _str(c, 1000) for c in (criteria if isinstance(criteria, list) else [])
                if _str(c, 1000)
            ][:30],
            source_excerpt=_str(it.get("source_excerpt"), 2000) or None,
        ))
    if not out:
        raise analyzers.AnalyzerError("No requirements were found in the document.")
    # Duplicate document keys: keep the first, let the rest be renumbered.
    seen: set[str] = set()
    for p in out:
        if p.key and p.key in seen:
            p.key, p.key_from_document = None, False
        elif p.key:
            seen.add(p.key)
    return out


def _merge_criteria(old: list, new_texts: list[str]) -> list[dict]:
    """New criteria list; keeps verification on criteria whose text is unchanged."""
    verified = {
        spec_diff._norm(c.get("text")): c for c in old or []
        if isinstance(c, dict) and c.get("verified")
    }
    return [
        verified.get(spec_diff._norm(t)) or {"text": t, "verified": False,
                                              "verified_by": None, "verified_at": None}
        for t in new_texts
    ]


def apply_version(
    db: Session,
    spec: Spec,
    parsed: list[spec_diff.Parsed],
    *,
    text: str,
    file_id: int | None,
) -> dict[str, int]:
    """Make `parsed` the spec's next version. Returns the added/changed/removed counts."""
    existing = list(spec.requirements)
    by_id = {r.id: r for r in existing}
    plan = spec_diff.plan_version(
        [
            spec_diff.Existing(
                id=r.id, key=r.key, key_origin=r.key_origin, statement=r.statement,
                source_excerpt=r.source_excerpt,
                acceptance_criteria=[c.get("text", "") for c in r.acceptance_criteria or []],
                change_state=r.change_state,
            )
            for r in existing
        ],
        parsed,
    )
    version = spec.version + 1
    first = spec.version == 0
    order = {id(p): i for i, p in enumerate(parsed)}

    # Every requirement starts the version unmarked; the plan re-marks what moved.
    for r in existing:
        if r.change_state != "removed":
            r.change_state = "unchanged"

    for m in plan.matches:
        req, p = by_id[m.existing_id], m.parsed
        was_removed = req.change_state == "removed"
        req.title, req.statement = p.title, p.statement
        req.kind, req.priority = p.kind, p.priority
        req.source_excerpt = p.source_excerpt
        req.acceptance_criteria = _merge_criteria(req.acceptance_criteria, p.acceptance_criteria)
        req.rank = order[id(p)]
        if p.key_from_document:
            req.key_origin = "document"
        if m.changed or was_removed:
            req.change_state = "added" if was_removed else "changed"
            req.changed_in_version = version
            # An AI check of the old wording says nothing about the new one.
            req.ai_check, req.ai_check_status = None, "none"
            for link in req.task_links:
                link.needs_review = True

    for key, p in plan.added:
        db.add(Requirement(
            spec_id=spec.id, key=key,
            key_origin="document" if p.key_from_document and key == p.key else "generated",
            title=p.title, statement=p.statement, kind=p.kind, priority=p.priority,
            acceptance_criteria=_merge_criteria([], p.acceptance_criteria),
            source_excerpt=p.source_excerpt, rank=order[id(p)],
            # The first version is the baseline, not a list of additions.
            change_state="unchanged" if first else "added",
            changed_in_version=None if first else version,
        ))

    for eid in plan.removed:
        req = by_id[eid]
        req.change_state = "removed"
        req.changed_in_version = version
        req.rank = MAX_REQUIREMENTS + req.rank
        for link in req.task_links:
            link.needs_review = True

    counts = plan.counts()
    if first:
        counts = {"added": len(parsed), "changed": 0, "removed": 0}
    spec.version = version
    spec.content_hash = text_hash(text)
    if file_id is not None:
        spec.reference_file_id = file_id
    db.add(SpecRevision(spec_id=spec.id, version=version, content_hash=spec.content_hash,
                        text=text, reference_file_id=file_id, changes=counts))
    return counts


def extract_with_llm(
    project, document: str, timeout: int | None = None
) -> tuple[list[spec_diff.Parsed], str | None]:
    """Requirements from free-form spec text via the project's provider: (parsed, model)."""
    provider = project.analysis_provider or settings.default_analysis_provider
    config = {"model": project.analysis_model}
    if timeout:
        config["timeout"] = timeout
    analyzer = analyzers.get_analyzer(provider, config=config)
    result = analyzer.analyze(_PROMPT.format(document=document))
    return parse_requirements(result.data), result.model


def extract_document_spec(db: Session, spec_id: int) -> None:
    """Background job: read the pending (or current) file and apply it. Never raises."""
    spec = db.get(Spec, spec_id)
    if spec is None:
        return
    try:
        if spec.source == "authored":
            _extract_authored(db, spec)
            return
        file_id = spec.pending_file_id or spec.reference_file_id
        file = db.get(ReferenceFile, file_id) if file_id else None
        text = (file.extracted_text or "") if file else ""
        if not text.strip():
            raise analyzers.AnalyzerError("The document has no extracted text.")

        if spec.version and text_hash(text) == spec.content_hash:
            # Same words as the current version: nothing to re-extract.
            spec.pending_file_id = None
            spec.reference_file_id = file.id
            spec.extract_status = "ready"
            db.commit()
            return

        document = refs.documents_text(db, [file.id], budget=settings.breakdown_max_prompt_chars)
        parsed, model = extract_with_llm(spec.project, document)

        apply_version(db, spec, parsed, text=text, file_id=file.id)
        spec.pending_file_id = None
        spec.extract_status = "ready"
        spec.extract_error = None
        spec.extract_model = model
        spec.synced_at = _now()
        db.commit()
        # New or renumbered keys may already be cited in tickets.
        scan_quietly(db, spec.project_id)
    except Exception as exc:  # noqa: BLE001 - failures land on the row
        db.rollback()
        log.warning("Spec %s extraction failed: %s", spec_id, exc)
        spec = db.get(Spec, spec_id)
        if spec is not None:
            spec.extract_status = "failed"
            spec.extract_error = str(exc)[:2000] or exc.__class__.__name__
            db.commit()


# --------------------------------------------------------- authored specs


def track_approved_doc(db: Session, doc: ProjectDoc) -> Spec | None:
    """After a BRD/PRD/SRS approval: its spec (created on first approval), claimed
    for extraction. None if the document isn't spec-bearing, or an extraction is
    already running — that run re-reads the document when it finishes, so the
    new approval isn't lost.
    """
    from app.services.project_doc_templates import SPEC_KINDS

    if doc.kind not in SPEC_KINDS or doc.approved_revision_id is None:
        return None
    spec = db.execute(select(Spec).where(Spec.project_doc_id == doc.id)).scalar_one_or_none()
    if spec is None:
        spec = Spec(project_id=doc.project_id, title=doc.title, source="authored",
                    project_doc_id=doc.id, status="approved")
        db.add(spec)
        db.commit()
        db.refresh(spec)
    return spec if claim_extraction(db, spec) else None


def _extract_authored(db: Session, spec: Spec) -> None:
    """Apply the document's approved text as the next version.

    Loops while the document is re-approved mid-extraction (a few times at
    most), so the spec always ends on the latest approval.
    """
    doc = spec.project_doc
    for _ in range(3):
        rev = doc.approved_revision if doc else None
        if rev is None:
            raise analyzers.AnalyzerError("The document has no approved version to read.")
        text = rev.markdown
        if not (spec.version and text_hash(text) == spec.content_hash):
            budget = settings.breakdown_max_prompt_chars
            document = text if len(text) <= budget else text[:budget] + "\n…(truncated)"
            # A full SRS carries dozens of requirements: allow a document-sized timeout.
            parsed, model = extract_with_llm(spec.project, document,
                                             timeout=settings.repo_doc_timeout_seconds)
            apply_version(db, spec, parsed, text=text, file_id=None)
            spec.extract_model = model
        spec.title = doc.title
        spec.status = "approved"
        spec.extract_status = "ready"
        spec.extract_error = None
        spec.synced_at = _now()
        db.commit()
        # Sessions don't expire on commit: reload the requirements just written
        # (for a second pass) and the document's latest approval.
        db.refresh(spec)
        db.refresh(doc)
        if doc.approved_revision_id == rev.id:
            break
    scan_quietly(db, spec.project_id)


# ------------------------------------------------------------- manual edits


def _next_generated_key(spec: Spec) -> str:
    nums = [int(m.group(1)) for r in spec.requirements
            if (m := re.match(r"^R-(\d+)$", r.key))]
    return f"R-{max(nums, default=0) + 1}"


def add_requirement(db: Session, spec: Spec, data) -> Requirement:
    _require_editable(spec)
    key = spec_diff.normalize_key(data.key) if data.key else _next_generated_key(spec)
    if any(r.key == key for r in spec.requirements):
        raise HTTPException(409, f"{key} already exists in this spec")
    req = Requirement(
        spec_id=spec.id, key=key, key_origin="manual", title=data.title.strip(),
        statement=data.statement.strip(), kind=data.kind, priority=data.priority,
        acceptance_criteria=_merge_criteria([], [c.strip() for c in data.acceptance_criteria
                                                 if c.strip()]),
        rank=max((r.rank for r in spec.requirements), default=-1) + 1,
        change_state="unchanged",
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    return req


def patch_requirement(db: Session, req: Requirement, data) -> None:
    _require_editable(req.spec)
    if data.title is not None:
        req.title = data.title.strip()
    if data.statement is not None:
        req.statement = data.statement.strip()
    if data.kind is not None:
        req.kind = data.kind
    if data.clear_priority:
        req.priority = None
    elif data.priority is not None:
        req.priority = data.priority
    if data.acceptance_criteria is not None:
        req.acceptance_criteria = _merge_criteria(
            req.acceptance_criteria, [c.strip() for c in data.acceptance_criteria if c.strip()]
        )
    db.commit()


def delete_requirement(db: Session, req: Requirement) -> None:
    _require_editable(req.spec)
    db.delete(req)
    db.commit()


# -------------------------------------------------------------------- links


def link_task(db: Session, req: Requirement, task_id: int, origin: str = "manual") -> None:
    task = db.get(Task, task_id)
    if task is None or task.project_id != req.spec.project_id:
        raise HTTPException(404, "Task not found in this project")
    exists = db.execute(
        select(RequirementTask).where(
            RequirementTask.requirement_id == req.id, RequirementTask.task_id == task_id
        )
    ).scalar_one_or_none()
    if exists is None:
        db.add(RequirementTask(requirement_id=req.id, task_id=task_id, origin=origin))
        db.commit()


def _link_or_404(db: Session, req: Requirement, task_id: int) -> RequirementTask:
    link = db.execute(
        select(RequirementTask).where(
            RequirementTask.requirement_id == req.id, RequirementTask.task_id == task_id
        )
    ).scalar_one_or_none()
    if link is None:
        raise HTTPException(404, "That task isn't linked to this requirement")
    return link


def unlink_task(db: Session, req: Requirement, task_id: int) -> None:
    db.delete(_link_or_404(db, req, task_id))
    db.commit()


def mark_reviewed(db: Session, req: Requirement, task_id: int) -> None:
    _link_or_404(db, req, task_id).needs_review = False
    db.commit()


# ------------------------------------------------- automatic linking (S3)


def requirements_for_sources(
    db: Session, file_ids: list[int] = (), doc_ids: list[int] = ()
) -> list[Requirement]:
    """Live requirements of the specs read from these uploaded files (their
    current version) or these project documents."""
    conds = []
    if file_ids:
        conds.append(Spec.reference_file_id.in_(file_ids))
    if doc_ids:
        conds.append(Spec.project_doc_id.in_(doc_ids))
    if not conds:
        return []
    return list(db.execute(
        select(Requirement)
        .join(Spec, Spec.id == Requirement.spec_id)
        .where(or_(*conds), Requirement.change_state != "removed")
        .order_by(Spec.title, Requirement.rank, Requirement.id)
        .options(selectinload(Requirement.spec))
    ).scalars().all())


def link_ai_requirements(
    db: Session, requirements: list[Requirement], links: list[tuple[int, list[str]]]
) -> int:
    """links: (task_id, requirement keys the breakdown tagged it with). No commit."""
    by_key: dict[str, list[Requirement]] = {}
    for req in requirements:
        by_key.setdefault(req.key, []).append(req)
    made = 0
    for task_id, keys in links:
        for key in dict.fromkeys(keys):
            matches = by_key.get(key, [])
            if len(matches) != 1:
                continue  # unknown, or the same key in two specs: don't guess
            db.add(RequirementTask(requirement_id=matches[0].id, task_id=task_id, origin="ai"))
            made += 1
    return made


# Keys worth scanning for: the document's or a person's own identifiers that
# look like identifiers (FR-001, REQ-12), not our generated R-n numbering
# (nobody writes those in tickets) or bare "US1" / "4.2" (too ambiguous).
_SCANNABLE = re.compile(r"^[A-Z][A-Z0-9]{0,9}-\d{1,5}$")


def scan_task_references(db: Session, project_id: int) -> dict[str, int]:
    """Link tasks whose title/description/criteria cite a requirement key.

    Only keys that are unique across the project's live requirements are used
    (spec-kit features all start at FR-001, so a bare FR-001 is ambiguous once
    there are two). Links made this way ("key_match") are re-derived each run;
    links of any other origin are left alone. No commit.
    """
    reqs = db.execute(
        select(Requirement.id, Requirement.key)
        .join(Spec, Spec.id == Requirement.spec_id)
        .where(
            Spec.project_id == project_id,
            Requirement.change_state != "removed",
            Requirement.key_origin.in_(("document", "manual")),
        )
    ).all()
    ids_by_key: dict[str, list[int]] = {}
    for rid, key in reqs:
        if _SCANNABLE.match(key):
            ids_by_key.setdefault(key, []).append(rid)
    unique = {k: ids[0] for k, ids in ids_by_key.items() if len(ids) == 1}
    ambiguous = len(ids_by_key) - len(unique)

    wanted: set[tuple[int, int]] = set()
    if unique:
        pattern = re.compile(
            r"(?<![A-Za-z0-9])(" + "|".join(re.escape(k) for k in sorted(unique, key=len, reverse=True))
            + r")(?![0-9])",
            re.IGNORECASE,
        )
        for tid, title, desc, ac in db.execute(
            select(Task.id, Task.title, Task.description, Task.acceptance_criteria)
            .where(Task.project_id == project_id)
        ).all():
            text = " ".join(filter(None, (title, desc, ac)))
            for key in {m.upper() for m in pattern.findall(text)}:
                wanted.add((unique[key], tid))

    existing = {
        (link.requirement_id, link.task_id): link
        for link in db.execute(
            select(RequirementTask)
            .join(Requirement, Requirement.id == RequirementTask.requirement_id)
            .join(Spec, Spec.id == Requirement.spec_id)
            .where(Spec.project_id == project_id)
        ).scalars()
    }
    removed = 0
    for pair, link in existing.items():
        if link.origin == "key_match" and pair not in wanted:
            db.delete(link)
            removed += 1
    added = 0
    for rid, tid in wanted - existing.keys():
        db.add(RequirementTask(requirement_id=rid, task_id=tid, origin="key_match"))
        added += 1
    return {"linked": added, "removed": removed, "ambiguous_keys": ambiguous}


def scan_quietly(db: Session, project_id: int) -> None:
    """Scan and commit; for hooks after syncs, where a failure mustn't spread."""
    try:
        scan_task_references(db, project_id)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("Requirement key scan failed for project %s: %s", project_id, exc)


def review_queue(db: Session, project_id: int) -> list[ReviewItem]:
    """Every link whose requirement changed (or was removed) since it was made."""
    links = db.execute(
        select(RequirementTask)
        .join(Requirement, Requirement.id == RequirementTask.requirement_id)
        .join(Spec, Spec.id == Requirement.spec_id)
        .where(Spec.project_id == project_id, RequirementTask.needs_review.is_(True))
        .options(
            selectinload(RequirementTask.requirement).selectinload(Requirement.spec),
            selectinload(RequirementTask.task),
        )
    ).scalars().all()
    items = [
        ReviewItem(
            requirement_id=link.requirement.id, spec_id=link.requirement.spec_id,
            spec_title=link.requirement.spec.title, key=link.requirement.key,
            title=link.requirement.title, statement=link.requirement.statement,
            change_state=link.requirement.change_state,
            changed_in_version=link.requirement.changed_in_version,
            task_id=link.task.id, task_key=tasks_svc.task_label(link.task),
            task_title=link.task.title,
            task_status_category=link.task.status_category.value,
        )
        for link in links
    ]
    return sorted(items, key=lambda i: (i.spec_title, i.key, i.task_key))
