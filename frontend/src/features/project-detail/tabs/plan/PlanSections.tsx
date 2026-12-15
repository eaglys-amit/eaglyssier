import { AlertTriangle, Plus, Save, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDate, formatPoints } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { PlanMilestone, PlanNode, PlanRisk, ProjectBrief, ProjectPlan, RiskCategory } from "@/types/api";

import { useBrief } from "../project-docs/useProjectDocs";
import { BreakdownTree } from "../scrums/BreakdownTree";
import { removeNode, setNode, toggleAccept, toWire, type DraftNode } from "../scrums/breakdown-draft";
import { usePlanMutations } from "./usePlan";

export const RISK_CATEGORIES: RiskCategory[] = [
  "schedule", "technical", "scope", "resource", "security", "compliance", "vendor", "business",
];

/** A draft node as the plan carries it: top-level nodes name their milestone. */
type PlanDraftNode = DraftNode & { milestone?: string | null };

/** The plan as edited in the browser: the tree nested for BreakdownTree. */
export interface PlanEdit {
  milestones: PlanMilestone[];
  tree: PlanDraftNode[];
  risks: PlanRisk[];
}

/** Back to the wire draft; unticked nodes are dropped (they won't be created). */
export function fromEdit(edit: PlanEdit) {
  const keep = (nodes: PlanDraftNode[]): PlanDraftNode[] =>
    nodes.filter((n) => n.accepted).map((n) => ({ ...n, children: keep(n.children) }));
  return { milestones: edit.milestones, nodes: toWire(keep(edit.tree)) as PlanNode[], risks: edit.risks };
}

function KeyChips({ keys }: { keys: string[] }) {
  if (!keys.length) return null;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {keys.map((k) => (
        <span key={k} className="rounded border px-1 font-mono text-[10px] text-muted-foreground">{k}</span>
      ))}
    </span>
  );
}

// ----------------------------------------------------------- planning window

/** Start, end, sprint length and velocity: saved on the brief, re-plans at once. */
export function PlanWindow({ projectId, plan, editable }: { projectId: number; plan: ProjectPlan; editable: boolean }) {
  const { data: brief } = useBrief(projectId);
  const { saveWindow } = usePlanMutations(projectId);
  const [form, setForm] = useState<Partial<ProjectBrief>>({});
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    if (brief && !dirty) setForm(brief);
  }, [brief, dirty]);
  const set = (patch: Partial<ProjectBrief>) => {
    setForm((f) => ({ ...f, ...patch }));
    setDirty(true);
  };
  const s = plan.settings;

  return (
    <form
      className="flex flex-wrap items-end gap-3 rounded-lg border bg-card px-4 py-3"
      onSubmit={(e) => {
        e.preventDefault();
        const { planned_start, planned_end, sprint_length_days, planned_velocity } = form;
        saveWindow.mutate({ planned_start, planned_end, sprint_length_days, planned_velocity },
                          { onSuccess: () => setDirty(false) });
      }}
    >
      <div className="grid gap-1.5">
        <Label htmlFor="pw-start" className="text-xs text-muted-foreground">Start</Label>
        <Input id="pw-start" type="date" className="h-8 w-40" disabled={!editable}
               value={form.planned_start ?? ""} onChange={(e) => set({ planned_start: e.target.value || null })} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="pw-end" className="text-xs text-muted-foreground">Planned end</Label>
        <Input id="pw-end" type="date" className="h-8 w-40" disabled={!editable}
               value={form.planned_end ?? ""} onChange={(e) => set({ planned_end: e.target.value || null })} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="pw-len" className="text-xs text-muted-foreground">Sprint length (days)</Label>
        <Input id="pw-len" type="number" min={5} max={42} className="h-8 w-28" disabled={!editable}
               value={form.sprint_length_days ?? 14}
               onChange={(e) => set({ sprint_length_days: Number(e.target.value) || 14 })} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="pw-vel" className="text-xs text-muted-foreground">Velocity (points / sprint)</Label>
        <Input id="pw-vel" type="number" min={1} className="h-8 w-36" disabled={!editable}
               placeholder={`${s.velocity} (from team size)`}
               value={form.planned_velocity ?? ""}
               onChange={(e) => set({ planned_velocity: e.target.value ? Number(e.target.value) : null })} />
      </div>
      <p className="min-w-48 flex-1 text-[11px] text-muted-foreground">
        {s.start_assumed ? `No start date set — planning from next Monday, ${formatDate(s.start)}. ` : ""}
        {s.velocity_assumed ? `Velocity assumed at ${s.velocity} points (8 per developer / tech lead). ` : ""}
        Saved on the project brief; the schedule follows.
      </p>
      {editable ? (
        <Button type="submit" size="sm" variant="outline" disabled={!dirty || saveWindow.isPending}>
          <Save className="size-3.5" /> Save window
        </Button>
      ) : null}
    </form>
  );
}

// ------------------------------------------------- milestones & deliverables

/** The deliverables map: each milestone, when it lands, and what it delivers. */
export function MilestonesSection({ plan, edit, onChange }: {
  plan: ProjectPlan;
  edit: PlanEdit;
  onChange: (e: PlanEdit) => void;
}) {
  const dates = new Map((plan.schedule?.milestones ?? []).map((m) => [m.key, m]));
  const setMilestone = (key: string, patch: Partial<PlanMilestone>) =>
    onChange({ ...edit, milestones: edit.milestones.map((m) => (m.key === key ? { ...m, ...patch } : m)) });

  return (
    <ol className="space-y-3">
      {edit.milestones.map((m) => {
        const d = dates.get(m.key);
        return (
          <li key={m.key} className="rounded-lg border bg-card">
            <div className="flex flex-wrap items-start gap-3 border-b px-4 py-3">
              <span className="mt-1.5 font-mono text-xs text-muted-foreground">{m.key}</span>
              <div className="min-w-0 flex-1 space-y-1">
                <Input value={m.name} aria-label="Milestone name"
                       onChange={(e) => setMilestone(m.key, { name: e.target.value })}
                       className="h-8 border-transparent bg-transparent px-1 font-semibold shadow-none focus-visible:border-input focus-visible:bg-background" />
                <Input value={m.goal ?? ""} aria-label="Goal" placeholder="Goal"
                       onChange={(e) => setMilestone(m.key, { goal: e.target.value || null })}
                       className="h-7 border-transparent bg-transparent px-1 text-xs text-muted-foreground shadow-none focus-visible:border-input focus-visible:bg-background" />
              </div>
              <div className="text-right text-xs">
                {d ? (
                  <>
                    <div className={cn("font-medium tabular-nums", d.over_end && "text-warning")}>
                      {formatDate(d.start)} → {formatDate(d.target)}
                    </div>
                    <div className="text-muted-foreground">
                      {d.stories} stories · {formatPoints(d.points)} pts
                      {d.over_end ? " · after the planned end" : ""}
                    </div>
                  </>
                ) : <span className="text-muted-foreground">save to schedule</span>}
              </div>
            </div>
            <ul className="divide-y">
              {m.deliverables.map((dl, j) => (
                <li key={j} className="flex items-start gap-3 px-4 py-2">
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium">{dl.name}</div>
                    {dl.description ? <div className="text-xs text-muted-foreground">{dl.description}</div> : null}
                    <div className="mt-1"><KeyChips keys={dl.requirement_keys} /></div>
                  </div>
                  <Button type="button" variant="ghost" size="icon-sm" className="text-muted-foreground"
                          onClick={() => setMilestone(m.key, { deliverables: m.deliverables.filter((_, k) => k !== j) })}>
                    <Trash2 className="size-3.5" />
                    <span className="sr-only">Remove {dl.name}</span>
                  </Button>
                </li>
              ))}
              {!m.deliverables.length ? (
                <li className="px-4 py-2 text-xs text-muted-foreground">No deliverables listed.</li>
              ) : null}
            </ul>
          </li>
        );
      })}
    </ol>
  );
}

// -------------------------------------------------------- epics and stories

export function WorkSection({ plan, edit, onChange }: {
  plan: ProjectPlan;
  edit: PlanEdit;
  onChange: (e: PlanEdit) => void;
}) {
  const deck = { points: plan.deck, needs_breakdown: plan.needs_breakdown, labels: {} };
  const setTree = (tree: PlanDraftNode[]) => onChange({ ...edit, tree });
  const lastKey = edit.milestones[edit.milestones.length - 1]?.key;
  const msOf = (n: PlanDraftNode) =>
    edit.milestones.some((m) => m.key === n.milestone) ? n.milestone! : lastKey;
  const sprintOf = (id: string) => plan.schedule?.node_sprint[id];
  const uncovered = plan.coverage?.uncovered ?? [];

  return (
    <div className="space-y-4">
      {uncovered.length ? (
        <div className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs">
          <span className="inline-flex items-center gap-1 font-medium">
            <AlertTriangle className="size-3.5" /> {uncovered.length} requirement(s) no story implements:
          </span>{" "}
          {uncovered.map((r) => `${r.key} ${r.title}`).join(" · ")}
        </div>
      ) : null}
      {edit.milestones.map((m) => {
        const roots = edit.tree.filter((n) => msOf(n) === m.key);
        return (
          <section key={m.key} className="space-y-1.5">
            <h3 className="text-sm font-semibold">
              <span className="mr-1.5 font-mono text-xs text-muted-foreground">{m.key}</span>{m.name}
            </h3>
            {roots.map((root) => (
              <div key={root.id} className="space-y-1">
                <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
                  <span>Milestone</span>
                  <Select value={msOf(root)} onValueChange={(v) => setTree(setNode(edit.tree, root.id, { milestone: v } as Partial<DraftNode>))}>
                    <SelectTrigger size="sm" className="h-6 w-52 text-xs"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {edit.milestones.map((o) => <SelectItem key={o.key} value={o.key}>{o.key} · {o.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                  {sprintOf(root.id) !== undefined ? <span>starts in Sprint {sprintOf(root.id)! + 1}</span> : null}
                </div>
                <BreakdownTree
                  nodes={[root]}
                  deck={deck}
                  onToggle={(id, accepted) => setTree(toggleAccept(edit.tree, id, accepted))}
                  onEdit={(id, patch) => setTree(setNode(edit.tree, id, patch))}
                  onRemove={(id) => setTree(removeNode(edit.tree, id))}
                />
              </div>
            ))}
            {!roots.length ? <p className="text-xs text-muted-foreground">No epics in this milestone.</p> : null}
          </section>
        );
      })}
      <p className="text-[11px] text-muted-foreground">
        Unticked items are dropped when you save. Stories are scheduled in this order — milestone, then epic, then story.
      </p>
    </div>
  );
}

// ------------------------------------------------------------------ schedule

export function ScheduleSection({ plan }: { plan: ProjectPlan }) {
  const s = plan.schedule!;
  const titles = new Map((plan.draft?.nodes ?? []).map((n) => [n.id, n.title]));
  const names = new Map((plan.draft?.milestones ?? []).map((m) => [m.key, m.name]));
  const velocity = plan.settings.velocity;
  const end = plan.settings.end;

  return (
    <div className="rounded-lg border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-28">Sprint</TableHead>
            <TableHead className="w-48">Dates</TableHead>
            <TableHead className="w-48">Points / velocity</TableHead>
            <TableHead>Stories</TableHead>
            <TableHead className="w-48">Milestones due</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {s.sprints.map((sp) => {
            const late = !!end && sp.end > end;
            return (
              <TableRow key={sp.index}>
                <TableCell className="font-medium">{sp.name}</TableCell>
                <TableCell className={cn("tabular-nums text-xs", late && "text-warning")}>
                  {formatDate(sp.start)} – {formatDate(sp.end)}
                  {late ? <div>after the planned end</div> : null}
                </TableCell>
                <TableCell className="whitespace-nowrap">
                  <div className="flex items-center gap-2">
                    <div className="h-1.5 w-24 overflow-hidden rounded bg-muted">
                      <div className={cn("h-full", sp.points > velocity ? "bg-warning" : "bg-primary")}
                           style={{ width: `${Math.min(100, (sp.points / velocity) * 100)}%` }} />
                    </div>
                    <span className="font-mono text-xs tabular-nums">{formatPoints(sp.points)} / {formatPoints(velocity)}</span>
                  </div>
                </TableCell>
                <TableCell className="text-xs text-muted-foreground">
                  {sp.node_ids.map((id) => titles.get(id) ?? id).join(" · ")}
                </TableCell>
                <TableCell>
                  <div className="flex flex-wrap gap-1">
                    {sp.milestones_due.map((k) => <Badge key={k} variant="secondary">{names.get(k) ?? k}</Badge>)}
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      <p className="border-t px-4 py-2 text-[11px] text-muted-foreground">
        Stories fill each sprint up to the velocity, in milestone then epic order; a story bigger than a sprint
        gets one to itself. Each milestone is due at the end of the sprint holding its last story.
      </p>
    </div>
  );
}

// --------------------------------------------------------------------- risks

const SCORES = [1, 2, 3, 4, 5];
const NONE = "none";

export function RisksSection({ edit, onChange }: { edit: PlanEdit; onChange: (e: PlanEdit) => void }) {
  const setRisk = (i: number, patch: Partial<PlanRisk>) =>
    onChange({ ...edit, risks: edit.risks.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
  const add = () => onChange({
    ...edit,
    risks: [...edit.risks, { title: "New risk", description: null, category: null, likelihood: 3, impact: 3,
                             mitigation: null, requirement_keys: [] }],
  });

  return (
    <div className="rounded-lg border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Risk</TableHead>
            <TableHead className="w-36">Category</TableHead>
            <TableHead className="w-20">Likelihood</TableHead>
            <TableHead className="w-20">Impact</TableHead>
            <TableHead className="w-16">Score</TableHead>
            <TableHead>Mitigation</TableHead>
            <TableHead className="w-10" />
          </TableRow>
        </TableHeader>
        <TableBody>
          {edit.risks.map((r, i) => (
            <TableRow key={i}>
              <TableCell className="min-w-56 break-words">
                <Input value={r.title} aria-label="Risk" className="h-8"
                       onChange={(e) => setRisk(i, { title: e.target.value })} />
                {r.description ? <p className="mt-1 text-xs text-muted-foreground">{r.description}</p> : null}
              </TableCell>
              <TableCell>
                <Select value={r.category ?? NONE}
                        onValueChange={(v) => setRisk(i, { category: v === NONE ? null : (v as RiskCategory) })}>
                  <SelectTrigger size="sm" className="h-8 w-32 capitalize"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NONE}>—</SelectItem>
                    {RISK_CATEGORIES.map((c) => <SelectItem key={c} value={c} className="capitalize">{c}</SelectItem>)}
                  </SelectContent>
                </Select>
              </TableCell>
              {(["likelihood", "impact"] as const).map((field) => (
                <TableCell key={field}>
                  <Select value={String(r[field])} onValueChange={(v) => setRisk(i, { [field]: Number(v) })}>
                    <SelectTrigger size="sm" className="h-8 w-16" aria-label={field}><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {SCORES.map((n) => <SelectItem key={n} value={String(n)}>{n}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </TableCell>
              ))}
              <TableCell><RiskScore score={r.likelihood * r.impact} /></TableCell>
              <TableCell>
                <Input value={r.mitigation ?? ""} aria-label="Mitigation" className="h-8"
                       onChange={(e) => setRisk(i, { mitigation: e.target.value || null })} />
              </TableCell>
              <TableCell>
                <Button type="button" variant="ghost" size="icon-sm" className="text-muted-foreground"
                        onClick={() => onChange({ ...edit, risks: edit.risks.filter((_, j) => j !== i) })}>
                  <Trash2 className="size-3.5" />
                  <span className="sr-only">Remove {r.title}</span>
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <div className="border-t px-4 py-2">
        <Button type="button" size="sm" variant="ghost" onClick={add}><Plus className="size-3.5" /> Add risk</Button>
      </div>
    </div>
  );
}

/** Likelihood × impact, coloured by band (≥15 high, ≥8 medium). */
export function RiskScore({ score }: { score: number }) {
  return (
    <span className={cn(
      "inline-flex min-w-8 justify-center rounded px-1.5 py-0.5 font-mono text-xs tabular-nums",
      score >= 15 ? "bg-destructive/15 text-destructive" : score >= 8 ? "bg-warning/15 text-warning" : "bg-muted text-muted-foreground",
    )}>
      {score}
    </span>
  );
}
