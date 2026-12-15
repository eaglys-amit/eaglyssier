import { CalendarRange, CheckCircle2, Loader2, Save, Sparkles } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorAlert } from "@/components/shared/ErrorAlert";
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
import { Label } from "@/components/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { formatDate, formatDateTime, formatPoints } from "@/lib/format";
import { useAccess } from "@/lib/permissions";
import type { ProjectPlan } from "@/types/api";

import { TabShell } from "@/features/project-detail/TabShell";
import { toDraft } from "./scrums/breakdown-draft";
import {
  fromEdit,
  MilestonesSection,
  PlanWindow,
  RisksSection,
  ScheduleSection,
  WorkSection,
  type PlanEdit,
} from "./plan/PlanSections";
import { JiraPushPanel } from "./plan/JiraPushPanel";
import { usePlan, usePlanMutations } from "./plan/usePlan";

const SECTIONS = [
  { key: "milestones", label: "Milestones & deliverables" },
  { key: "work", label: "Epics & stories" },
  { key: "schedule", label: "Schedule" },
  { key: "risks", label: "Risks" },
] as const;
type Section = (typeof SECTIONS)[number]["key"];

function seed(plan: ProjectPlan): PlanEdit | null {
  if (!plan.draft) return null;
  return {
    milestones: plan.draft.milestones,
    tree: toDraft(plan.draft.nodes),
    risks: plan.draft.risks,
  };
}

/**
 * The plan drafted from the approved documents. The draft is edited here in
 * the browser and saved back; the schedule is always the server's, computed
 * from the saved draft and the planning window, so a save (or a window
 * change) re-plans. Accepting creates the work and leaves this page as a
 * record of what was accepted.
 */
export function PlanTab({ projectId }: { projectId: number }) {
  const { data: plan, isPending, error } = usePlan(projectId);
  const access = useAccess(projectId);
  const canEdit = access.can("roadmap");
  const canAccept = access.can("plan");
  const m = usePlanMutations(projectId);
  const [params, setParams] = useSearchParams();
  const section = SECTIONS.find((s) => s.key === params.get("section"))?.key ?? ("milestones" as Section);

  const [edit, setEdit] = useState<PlanEdit | null>(null);
  const [dirty, setDirty] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [instructions, setInstructions] = useState("");

  useEffect(() => {
    if (plan && !dirty) setEdit(seed(plan));
  }, [plan, dirty]);

  const change = (next: PlanEdit) => {
    setEdit(next);
    setDirty(true);
  };
  const accepted = plan?.status === "accepted";
  const running = plan?.status === "running";
  const editable = canEdit && !accepted && !running;
  const counts = useMemo(() => {
    const nodes = plan?.draft?.nodes ?? [];
    const parents = new Set(nodes.map((n) => n.parent).filter(Boolean));
    return { epics: nodes.filter((n) => !n.parent).length, stories: nodes.filter((n) => !parents.has(n.id)).length };
  }, [plan]);

  if (isPending) {
    return <TabShell tab="plan"><TableSkeleton rows={8} /></TabShell>;
  }
  if (error || !plan) {
    return <TabShell tab="plan"><ErrorAlert message="Could not load the plan." /></TabShell>;
  }

  const actions = (
    <div className="flex flex-wrap items-center gap-2">
      {plan.draft ? (
        <Tabs value={section} onValueChange={(v) => setParams((p) => {
          const n = new URLSearchParams(p);
          n.set("section", v);
          return n;
        }, { replace: true })}>
          <TabsList>
            {SECTIONS.map((s) => <TabsTrigger key={s.key} value={s.key}>{s.label}</TabsTrigger>)}
          </TabsList>
        </Tabs>
      ) : null}
      {canEdit && !accepted ? (
        <Button size="sm" variant="outline" disabled={running || !!plan.gate_reason || dirty}
                title={plan.gate_reason ?? (dirty ? "Save or discard your edits first" : undefined)}
                onClick={() => { setInstructions(plan.instructions ?? ""); setGenerating(true); }}>
          {running ? <Loader2 className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5" />}
          {running ? "Drafting…" : plan.draft ? "Regenerate" : "Generate plan"}
        </Button>
      ) : null}
      {dirty && edit ? (
        <>
          <Button size="sm" variant="ghost" onClick={() => { setDirty(false); setEdit(seed(plan)); }}>Discard</Button>
          <Button size="sm" disabled={m.save.isPending}
                  onClick={() => m.save.mutate(fromEdit(edit), { onSuccess: () => setDirty(false) })}>
            <Save className="size-3.5" /> Save & reschedule
          </Button>
        </>
      ) : null}
      {canAccept && plan.status === "ready" && plan.draft && plan.schedule ? (
        <ConfirmDialog
          trigger={
            <Button size="sm" disabled={dirty || m.accept.isPending}
                    title={dirty ? "Save your edits first" : undefined}>
              <CheckCircle2 className="size-3.5" /> Accept plan
            </Button>
          }
          title="Accept this plan?"
          description={
            `This creates ${plan.schedule.sprints.length} sprint(s), ${plan.draft.milestones.length} milestone(s), ` +
            `${counts.epics} epic(s) with ${counts.stories} stories, the planned deliverables and ` +
            `${plan.draft.risks.length} risk(s) in this project. From then on they're tracked like any other work.`
          }
          confirmLabel="Accept and create"
          destructive={false}
          onConfirm={() => m.accept.mutate()}
        />
      ) : null}
    </div>
  );

  return (
    <TabShell tab="plan" actions={actions} flat>
      <div className="flex flex-col gap-4">
        <PlanWindow projectId={projectId} plan={plan} editable={canEdit && !accepted} />

        {running ? (
          <div className="flex items-center gap-2 rounded-md border bg-muted/40 px-3 py-2 text-sm">
            <Loader2 className="size-4 animate-spin" />
            Drafting milestones, epics and stories, deliverables and risks from the approved documents… this can take a few minutes.
          </div>
        ) : null}
        {plan.status === "failed" && plan.error ? <ErrorAlert message={`Plan generation failed: ${plan.error}`} /> : null}
        {plan.stale ? (
          <div className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm">
            A document was approved again since this plan was drafted — regenerate to plan from the latest versions.
          </div>
        ) : null}
        {accepted ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-success/40 bg-success/10 px-3 py-2 text-sm">
            <CheckCircle2 className="size-4 text-success" />
            <span>
              Accepted {formatDateTime(plan.accepted_at)} by {plan.accepted_by ?? "—"}:{" "}
              {plan.created?.sprint_ids.length ?? 0} sprints, {plan.created?.milestone_ids.length ?? 0} milestones,{" "}
              {plan.created?.task_ids.length ?? 0} epics and stories, {plan.created?.deliverable_ids.length ?? 0} deliverables,{" "}
              {plan.created?.risk_ids.length ?? 0} risks.
            </span>
            <Link className="text-primary hover:underline" to={`/projects/${projectId}/milestones`}>Roadmap →</Link>
            <Link className="text-primary hover:underline" to={`/projects/${projectId}/scrums`}>Board →</Link>
          </div>
        ) : null}
        {accepted ? <JiraPushPanel projectId={projectId} plan={plan} canPush={canAccept} /> : null}

        {!plan.draft || !edit ? (
          !running ? (
            <EmptyState
              icon={CalendarRange}
              title={plan.gate_reason ? "Not ready to plan yet" : "No plan yet"}
              hint={plan.gate_reason ?? (
                `Generate a plan from the approved ${plan.documents.map((d) => d.kind.toUpperCase()).join(", ")}: ` +
                "milestones, epics and stories, a sprint schedule, deliverables and risks."
              )}
            />
          ) : null
        ) : (
          <>
            <Summary plan={plan} counts={counts} />
            {dirty ? (
              <p className="text-xs text-muted-foreground">Unsaved edits — dates and sprints update when you save.</p>
            ) : null}
            {/* Disabled fieldset: everything inside goes read-only at once. */}
            <fieldset disabled={!editable} className="contents">
              {section === "milestones" ? <MilestonesSection plan={plan} edit={edit} onChange={change} /> : null}
              {section === "work" ? <WorkSection plan={plan} edit={edit} onChange={change} /> : null}
              {section === "schedule" ? <ScheduleSection plan={plan} /> : null}
              {section === "risks" ? <RisksSection edit={edit} onChange={change} /> : null}
            </fieldset>
          </>
        )}
      </div>

      <Dialog open={generating} onOpenChange={setGenerating}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{plan.draft ? "Regenerate the plan" : "Generate the plan"}</DialogTitle>
            <DialogDescription>
              Drafted from the approved {plan.documents.map((d) => `${d.kind.toUpperCase()} v${d.approved_version}`).join(", ")}
              {plan.draft ? ". This replaces the current draft." : "."}
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor="plan-instructions">Instructions (optional)</Label>
            <Textarea id="plan-instructions" rows={4} value={instructions}
                      onChange={(e) => setInstructions(e.target.value)}
                      placeholder="e.g. Ship an internal pilot first; payments integration is the riskiest part." />
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setGenerating(false)}>Cancel</Button>
            <Button disabled={m.generate.isPending}
                    onClick={() => m.generate.mutate(instructions, { onSuccess: () => setGenerating(false) })}>
              <Sparkles className="size-3.5" /> {plan.draft ? "Regenerate" : "Generate"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </TabShell>
  );
}

function Summary({ plan, counts }: { plan: ProjectPlan; counts: { epics: number; stories: number } }) {
  const s = plan.schedule!;
  const items: [string, string, boolean?][] = [
    ["Milestones", String(plan.draft!.milestones.length)],
    ["Epics · stories", `${counts.epics} · ${counts.stories}`],
    ["Points", formatPoints(s.total_points) + (s.unestimated ? ` (+${s.unestimated} unestimated)` : "")],
    ["Sprints", String(s.sprints.length)],
    ["Finishes", formatDate(s.finish), s.over_end],
    ["Requirements covered", plan.coverage ? `${plan.coverage.covered} of ${plan.coverage.total}` : "—",
     !!plan.coverage && plan.coverage.covered < plan.coverage.total],
  ];
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
      {items.map(([label, value, warn]) => (
        <div key={label} className="rounded-lg border bg-card px-3 py-2">
          <div className="text-[11px] text-muted-foreground">{label}</div>
          <div className={`text-sm font-semibold tabular-nums ${warn ? "text-warning" : ""}`}>{value}</div>
        </div>
      ))}
      {plan.model && plan.generated_at ? (
        <p className="col-span-full text-[11px] text-muted-foreground">
          Drafted {formatDateTime(plan.generated_at)} via {plan.model}
          {plan.default_deck ? " · estimated on a default 1–13 scale (no story-point scale set on Capacity)" : ""}
          {s.over_end ? " · finishes after the planned end" : ""}
        </p>
      ) : null}
    </div>
  );
}
