import { useQuery } from "@tanstack/react-query";
import { Pencil, Plus, ShieldAlert, Trash2 } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { EmptyState } from "@/components/shared/EmptyState";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { TableSkeleton } from "@/components/shared/TableSkeleton";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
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
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { useAccess } from "@/lib/permissions";
import { qk } from "@/lib/query-keys";
import type { ProjectMembers, Risk, RiskCategory, RiskStatus } from "@/types/api";

import { RISK_CATEGORIES, RiskScore } from "../plan/PlanSections";
import { type RiskInput, useRiskMutations, useRisks } from "../plan/usePlan";

const STATUSES: { key: RiskStatus; label: string; variant: "warning" | "running" | "success" | "neutral" }[] = [
  { key: "open", label: "Open", variant: "warning" },
  { key: "mitigating", label: "Mitigating", variant: "running" },
  { key: "closed", label: "Closed", variant: "success" },
  { key: "accepted", label: "Accepted", variant: "neutral" },
];
const NONE = "none";
const SCORES = [1, 2, 3, 4, 5];

const blank: RiskInput = {
  title: "", description: null, category: null, likelihood: 3, impact: 3,
  owner_member_id: null, mitigation: null, status: "open",
};

/**
 * The project's risk register: seeded by an accepted plan, kept up by hand.
 * Open risks first, by likelihood × impact; the executive report lists the
 * top ones.
 */
export function RiskRegister({ projectId }: { projectId: number }) {
  const { data: risks, isPending } = useRisks(projectId);
  const canEdit = useAccess(projectId).can("roadmap");
  const m = useRiskMutations(projectId);
  const [editing, setEditing] = useState<{ id: number | null; form: RiskInput } | null>(null);

  if (isPending) return <TableSkeleton rows={5} />;

  const open = (r?: Risk) => setEditing(r ? {
    id: r.id,
    form: {
      title: r.title, description: r.description, category: r.category, likelihood: r.likelihood,
      impact: r.impact, owner_member_id: r.owner_member_id, mitigation: r.mitigation, status: r.status,
    },
  } : { id: null, form: blank });

  return (
    <div className="space-y-3">
      {canEdit ? (
        <div className="flex justify-end">
          <Button size="sm" variant="outline" onClick={() => open()}><Plus className="size-3.5" /> Add risk</Button>
        </div>
      ) : null}
      {!risks?.length ? (
        <EmptyState icon={ShieldAlert} title="No risks recorded"
                    hint="Accepting a project plan seeds the register; add risks here as they come up." />
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-24">Key</TableHead>
                  <TableHead>Risk</TableHead>
                  <TableHead className="w-28">Category</TableHead>
                  <TableHead className="w-24">Score</TableHead>
                  <TableHead className="w-36">Owner</TableHead>
                  <TableHead>Mitigation</TableHead>
                  <TableHead className="w-28">Status</TableHead>
                  {canEdit ? <TableHead className="w-20" /> : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {risks.map((r) => {
                  const st = STATUSES.find((s) => s.key === r.status) ?? STATUSES[0];
                  const closed = r.status === "closed" || r.status === "accepted";
                  return (
                    <TableRow key={r.id} className={closed ? "opacity-60" : undefined}>
                      <TableCell className="font-mono text-xs whitespace-nowrap">{r.key}</TableCell>
                      <TableCell className="min-w-64 break-words">
                        <div className="font-medium">{r.title}</div>
                        {r.description ? <div className="text-xs text-muted-foreground">{r.description}</div> : null}
                      </TableCell>
                      <TableCell className="text-xs capitalize">{r.category ?? "—"}</TableCell>
                      <TableCell>
                        <RiskScore score={r.score} />
                        <span className="ml-1.5 text-[11px] text-muted-foreground">{r.likelihood}×{r.impact}</span>
                      </TableCell>
                      <TableCell className="text-xs">{r.owner_name ?? "—"}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{r.mitigation ?? "—"}</TableCell>
                      <TableCell>
                        <StatusBadge variant={st.variant} label={st.label} />
                        {r.source === "plan" ? <Badge variant="outline" className="ml-1 text-[10px]">plan</Badge> : null}
                      </TableCell>
                      {canEdit ? (
                        <TableCell>
                          <div className="flex">
                            <Button variant="ghost" size="icon-sm" onClick={() => open(r)}>
                              <Pencil className="size-3.5" /><span className="sr-only">Edit {r.key}</span>
                            </Button>
                            <ConfirmDialog
                              trigger={
                                <Button variant="ghost" size="icon-sm" className="text-muted-foreground">
                                  <Trash2 className="size-3.5" /><span className="sr-only">Delete {r.key}</span>
                                </Button>
                              }
                              title={`Delete ${r.key}?`}
                              description="To keep it on record, set it to Closed or Accepted instead."
                              onConfirm={() => m.remove.mutate(r.id)}
                            />
                          </div>
                        </TableCell>
                      ) : null}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      {editing ? (
        <RiskDialog
          projectId={projectId}
          initial={editing.form}
          isNew={editing.id === null}
          pending={m.create.isPending || m.update.isPending}
          onClose={() => setEditing(null)}
          onSave={(form) => {
            const done = { onSuccess: () => setEditing(null) };
            if (editing.id === null) m.create.mutate(form, done);
            else m.update.mutate({ id: editing.id, ...form }, done);
          }}
        />
      ) : null}
    </div>
  );
}

function RiskDialog({ projectId, initial, isNew, pending, onClose, onSave }: {
  projectId: number;
  initial: RiskInput;
  isNew: boolean;
  pending: boolean;
  onClose: () => void;
  onSave: (form: RiskInput) => void;
}) {
  const [form, setForm] = useState(initial);
  const set = (patch: Partial<RiskInput>) => setForm((f) => ({ ...f, ...patch }));
  const { data: members } = useQuery({
    queryKey: qk.projectMembers(projectId),
    queryFn: () => api.get<ProjectMembers>(`/projects/${projectId}/members`),
  });

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{isNew ? "Add a risk" : "Edit risk"}</DialogTitle>
        </DialogHeader>
        <form id="risk-form" className="grid gap-3" onSubmit={(e) => {
          e.preventDefault();
          onSave({ ...form, title: form.title.trim() });
        }}>
          <div className="grid gap-1.5">
            <Label htmlFor="risk-title">Risk</Label>
            <Input id="risk-title" required value={form.title} onChange={(e) => set({ title: e.target.value })} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="risk-desc">Description</Label>
            <Textarea id="risk-desc" rows={2} value={form.description ?? ""}
                      onChange={(e) => set({ description: e.target.value || null })} />
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="grid gap-1.5">
              <Label>Category</Label>
              <Select value={form.category ?? NONE}
                      onValueChange={(v) => set({ category: v === NONE ? null : (v as RiskCategory) })}>
                <SelectTrigger className="capitalize"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>—</SelectItem>
                  {RISK_CATEGORIES.map((c) => <SelectItem key={c} value={c} className="capitalize">{c}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            {(["likelihood", "impact"] as const).map((field) => (
              <div key={field} className="grid gap-1.5">
                <Label className="capitalize">{field}</Label>
                <Select value={String(form[field])} onValueChange={(v) => set({ [field]: Number(v) })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {SCORES.map((n) => <SelectItem key={n} value={String(n)}>{n}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            ))}
            <div className="grid gap-1.5">
              <Label>Status</Label>
              <Select value={form.status} onValueChange={(v) => set({ status: v as RiskStatus })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {STATUSES.map((s) => <SelectItem key={s.key} value={s.key}>{s.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>
          <div className="grid gap-1.5">
            <Label>Owner</Label>
            <Select value={form.owner_member_id ? String(form.owner_member_id) : NONE}
                    onValueChange={(v) => set({ owner_member_id: v === NONE ? null : Number(v) })}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>No owner</SelectItem>
                {(members?.members ?? []).map((mb) => (
                  <SelectItem key={mb.id} value={String(mb.id)}>{mb.display_name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="risk-mit">Mitigation</Label>
            <Textarea id="risk-mit" rows={2} value={form.mitigation ?? ""}
                      onChange={(e) => set({ mitigation: e.target.value || null })} />
          </div>
        </form>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button type="submit" form="risk-form" disabled={pending || !form.title.trim()}>
            {isNew ? "Add risk" : "Save"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
