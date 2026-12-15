import { CheckCircle2, Download, Loader2, Send, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { ErrorAlert } from "@/components/shared/ErrorAlert";
import { Markdown } from "@/components/shared/Markdown";
import { TableSkeleton } from "@/components/shared/TableSkeleton";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useAccess } from "@/lib/permissions";
import type { ProjectDocDetail } from "@/types/api";

import { DocEditor } from "../repo-docs/DocEditor";
import { docStatusBadge } from "./doc-status";
import { useProjectDoc, useProjectDocMutations } from "./useProjectDocs";

const CURRENT = "current";

/**
 * One lifecycle document: preview / edit the working copy, draft it with AI,
 * submit it for review, approve it, and look back at earlier revisions.
 * The clobber guards follow repo-docs' DocPane: the editable copy is seeded
 * only while there are no unsaved edits, and saves carry the rev they started
 * from.
 */
export function ProjectDocPane({ projectId, docId, onDirtyChange }: {
  projectId: number;
  docId: number;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const { data: doc, isPending, error } = useProjectDoc(docId);
  const access = useAccess(projectId);
  const canEdit = access.can("spec");
  const canApprove = access.can("approve");
  const m = useProjectDocMutations(projectId);

  const [view, setView] = useState<"preview" | "edit">("preview");
  const [draft, setDraft] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [baseRev, setBaseRev] = useState(0);
  const [revision, setRevision] = useState<string>(CURRENT);
  const [revisionText, setRevisionText] = useState<string | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [approving, setApproving] = useState(false);
  const [text, setText] = useState("");

  useEffect(() => {
    if (doc && !dirty) {
      setDraft(doc.markdown);
      setBaseRev(doc.rev);
    }
  }, [doc, dirty]);
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);
  useEffect(() => {
    if (revision === CURRENT) return setRevisionText(null);
    api
      .get<{ markdown: string }>(`/project-docs/${docId}/revisions/${revision}`)
      .then((r) => setRevisionText(r.markdown))
      .catch(() => setRevisionText(null));
  }, [revision, docId]);

  if (isPending) return <TableSkeleton rows={6} />;
  if (error || !doc) return <ErrorAlert message="Could not load this document." />;

  const busy = doc.gen_status === "queued" || doc.gen_status === "running";
  const stale = dirty && doc.rev !== baseRev;
  const body = revisionText ?? draft ?? doc.markdown;
  const canSubmit = canEdit && doc.has_content && !busy &&
    (doc.status === "draft" || doc.unapproved_changes);
  const canApproveNow = canApprove && doc.has_content && !busy && !dirty &&
    (doc.status !== "approved" || doc.unapproved_changes);

  return (
    <div className="flex flex-col gap-3 lg:h-full">
      <div className="flex shrink-0 flex-wrap items-start justify-between gap-3 rounded-lg border bg-card px-4 py-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold tracking-tight">{doc.title}</h2>
            {docStatusBadge(doc)}
          </div>
          <p className="text-xs text-muted-foreground">{doc.purpose}</p>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            {doc.approved_version
              ? `Approved v${doc.approved_version} by ${doc.approved_by ?? "—"} · ${formatDateTime(doc.approved_at)}`
              : "Not approved yet"}
            {doc.gen_model && doc.generated_at ? ` · last AI draft ${formatDateTime(doc.generated_at)} via ${doc.gen_model}` : ""}
          </p>
          {doc.spec_id ? (
            <Link
              to={`/projects/${projectId}/specs?spec=${doc.spec_id}`}
              className={`mt-0.5 inline-flex items-center gap-1 text-[11px] hover:underline ${
                doc.spec_extract_status === "failed" ? "text-destructive" : "text-primary"
              }`}
            >
              {doc.spec_extract_status === "running" ? (
                <>
                  <Loader2 className="size-3 animate-spin" /> Reading the approved version into Specs…
                </>
              ) : doc.spec_extract_status === "failed" ? (
                "Reading requirements failed — open the spec to retry"
              ) : (
                "Requirements tracked in Specs →"
              )}
            </Link>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {canEdit ? (
            <Button size="sm" variant="outline" disabled={busy || dirty} onClick={() => { setText(""); setDrafting(true); }}
                    title={dirty ? "Save or revert your edits first" : undefined}>
              {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5" />}
              {busy ? "Drafting…" : doc.has_content ? "Redraft with AI" : "Draft with AI"}
            </Button>
          ) : null}
          {canSubmit ? (
            <Button size="sm" variant="outline" disabled={dirty || m.submit.isPending} onClick={() => m.submit.mutate(doc.id)}>
              <Send className="size-3.5" /> Submit for review
            </Button>
          ) : null}
          {canApproveNow ? (
            <Button size="sm" onClick={() => { setText(""); setApproving(true); }}>
              <CheckCircle2 className="size-3.5" /> Approve
            </Button>
          ) : null}
          <Button asChild size="sm" variant="ghost">
            <a href={`/api/project-docs/${doc.id}/download`}>
              <Download className="size-3.5" />
              <span className="sr-only">Download</span>
            </a>
          </Button>
        </div>
      </div>

      {doc.gen_status === "failed" && doc.gen_error ? (
        <ErrorAlert message={`AI draft failed: ${doc.gen_error}`} />
      ) : null}
      {busy ? (
        <div className="flex shrink-0 items-center gap-2 rounded-md border bg-muted/40 px-3 py-2 text-sm">
          <Loader2 className="size-4 animate-spin" />
          {doc.gen_status === "queued" ? "Waiting for the documents before it to be drafted…" : "Drafting with AI…"}
        </div>
      ) : null}

      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
        <Tabs value={view} onValueChange={(v) => setView(v as "preview" | "edit")}>
          <TabsList>
            <TabsTrigger value="preview">Preview</TabsTrigger>
            <TabsTrigger value="edit" disabled={!canEdit || busy || revision !== CURRENT}>Edit</TabsTrigger>
          </TabsList>
        </Tabs>
        {doc.revisions.length ? (
          <Select value={revision} onValueChange={(v) => { setRevision(v); if (v !== CURRENT) setView("preview"); }}>
            <SelectTrigger size="sm" className="w-64" aria-label="Revision">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={CURRENT}>Working copy{dirty ? " (unsaved edits)" : ""}</SelectItem>
              {doc.revisions.map((r) => (
                <SelectItem key={r.version} value={String(r.version)}>
                  v{r.version} · {r.kind === "approval" ? "approved" : "AI draft"} · {formatDateTime(r.created_at)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : null}
      </div>

      {view === "edit" && revision === CURRENT ? (
        <div className="flex min-h-[28rem] flex-col lg:min-h-0 lg:flex-1">
          <DocEditor
            value={draft ?? ""}
            dirty={dirty}
            saving={m.save.isPending}
            stale={stale}
            onChange={(v) => { setDraft(v); setDirty(true); }}
            onRevert={() => setDirty(false)}
            onSave={() =>
              m.save.mutate(
                { id: doc.id, markdown: draft ?? "", baseRev },
                { onSuccess: (d: ProjectDocDetail) => { setDirty(false); setBaseRev(d.rev); } },
              )
            }
          />
        </div>
      ) : (
        <div className="rounded-lg border bg-card px-5 py-4 lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
          {revisionText !== null ? (
            <p className="mb-3 text-xs text-muted-foreground">Viewing revision v{revision} (read-only).</p>
          ) : null}
          <Markdown source={body} />
        </div>
      )}

      <Dialog open={drafting} onOpenChange={setDrafting}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{doc.has_content ? "Redraft" : "Draft"} {doc.title} with AI</DialogTitle>
            <DialogDescription>
              Written from the project brief{doc.depends_on.length ? " and the documents it builds on (their approved versions where there are any)" : ""}.
              {doc.has_content ? " This replaces the working copy; approved versions stay in the revision list." : ""}
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor="instr">Extra instructions (optional)</Label>
            <Textarea id="instr" rows={4} value={text} onChange={(e) => setText(e.target.value)}
                      placeholder="e.g. Mobile first. Keep payments out of scope for the MVP." />
          </div>
          <DialogFooter>
            <Button disabled={m.draft.isPending}
                    onClick={() => m.draft.mutate({ id: doc.id, instructions: text.trim() }, { onSuccess: () => setDrafting(false) })}>
              <Sparkles className="size-4" /> {m.draft.isPending ? "Starting…" : "Draft"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={approving} onOpenChange={setApproving}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Approve {doc.title}?</DialogTitle>
            <DialogDescription>
              The current text becomes version {(doc.revisions[0]?.version ?? 0) + 1}. Requirements tracking and the
              generated plan use the approved version until it is approved again.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor="note">Note (optional)</Label>
            <Input id="note" value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. Signed off in steering meeting" />
          </div>
          <DialogFooter>
            <Button disabled={m.approve.isPending}
                    onClick={() => m.approve.mutate({ id: doc.id, note: text.trim() }, { onSuccess: () => setApproving(false) })}>
              <CheckCircle2 className="size-4" /> Approve
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
