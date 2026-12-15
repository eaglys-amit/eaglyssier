import { Save } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAccess } from "@/lib/permissions";
import type { ProjectBrief } from "@/types/api";

import { useBrief, useProjectDocMutations } from "./useProjectDocs";

const EMPTY: ProjectBrief = {
  brief: "",
  planned_start: null,
  planned_end: null,
  sprint_length_days: 14,
  planned_velocity: null,
};

/**
 * The starting point for everything: what the project is, plus the planning
 * window a generated plan is later scheduled into. Every AI draft reads it.
 */
export function BriefForm({ projectId }: { projectId: number }) {
  const { data } = useBrief(projectId);
  const editable = useAccess(projectId).can("spec");
  const { saveBrief } = useProjectDocMutations(projectId);
  const [form, setForm] = useState<ProjectBrief>(EMPTY);
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (data && !dirty) setForm({ ...data, brief: data.brief ?? "" });
  }, [data, dirty]);

  const set = (patch: Partial<ProjectBrief>) => {
    setForm((f) => ({ ...f, ...patch }));
    setDirty(true);
  };

  return (
    <form
      className="flex flex-col gap-4 lg:h-full"
      onSubmit={(e) => {
        e.preventDefault();
        saveBrief.mutate(
          { ...form, brief: form.brief?.trim() || null },
          { onSuccess: () => setDirty(false) },
        );
      }}
    >
      <div className="rounded-lg border bg-card px-4 py-3">
        <div className="text-sm font-medium">Project brief</div>
        <p className="text-xs text-muted-foreground">
          The problem, who it's for, goals, scope, constraints and anything already decided. The AI
          drafts the BRD from this, then each document from the ones before it.
        </p>
      </div>
      <div className="grid gap-1.5 lg:min-h-0 lg:flex-1">
        <Label htmlFor="brief" className="sr-only">Brief</Label>
        <Textarea
          id="brief"
          value={form.brief ?? ""}
          disabled={!editable}
          onChange={(e) => set({ brief: e.target.value })}
          placeholder={"e.g. Rebuild checkout so returning customers can pay in one click.\nUsers: shoppers on web and mobile.\nGoal: halve checkout time and cut drop-off by 20% by Q2.\nConstraints: must keep the existing payment provider…"}
          className="min-h-48 resize-none text-sm leading-relaxed lg:h-full [field-sizing:fixed]"
        />
      </div>
      <div className="flex flex-wrap items-end gap-3 rounded-lg border bg-card px-4 py-3">
        <div className="grid gap-1.5">
          <Label htmlFor="ps" className="text-xs text-muted-foreground">Planned start</Label>
          <Input id="ps" type="date" className="h-8 w-40" disabled={!editable}
                 value={form.planned_start ?? ""} onChange={(e) => set({ planned_start: e.target.value || null })} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="pe" className="text-xs text-muted-foreground">Planned end</Label>
          <Input id="pe" type="date" className="h-8 w-40" disabled={!editable}
                 value={form.planned_end ?? ""} onChange={(e) => set({ planned_end: e.target.value || null })} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="sl" className="text-xs text-muted-foreground">Sprint length (days)</Label>
          <Input id="sl" type="number" min={5} max={42} className="h-8 w-28" disabled={!editable}
                 value={form.sprint_length_days}
                 onChange={(e) => set({ sprint_length_days: Number(e.target.value) || 14 })} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="pv" className="text-xs text-muted-foreground">Velocity (points / sprint)</Label>
          <Input id="pv" type="number" min={1} className="h-8 w-36" disabled={!editable}
                 placeholder="estimate from team"
                 value={form.planned_velocity ?? ""}
                 onChange={(e) => set({ planned_velocity: e.target.value ? Number(e.target.value) : null })} />
        </div>
        {editable ? (
          <Button type="submit" size="sm" className="ml-auto" disabled={!dirty || saveBrief.isPending}>
            <Save className="size-4" /> {saveBrief.isPending ? "Saving…" : "Save brief"}
          </Button>
        ) : null}
      </div>
    </form>
  );
}
