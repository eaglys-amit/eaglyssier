import { useQueryClient } from "@tanstack/react-query";
import { Loader2, Send } from "lucide-react";
import { useEffect, useRef } from "react";

import { ErrorAlert } from "@/components/shared/ErrorAlert";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import type { ProjectPlan, PushLogEntry } from "@/types/api";

import { usePlanMutations } from "./usePlan";

const RESULT: Record<PushLogEntry["result"], { label: string; variant: "success" | "neutral" | "warning" | "failed" }> = {
  created: { label: "Created", variant: "success" },
  existing: { label: "Already in Jira", variant: "neutral" },
  skipped: { label: "Skipped", variant: "warning" },
  failed: { label: "Failed", variant: "failed" },
};

/**
 * After acceptance: create the plan's versions, epics, stories and sprints in
 * Jira. Safe to run again — what's already there is skipped — so a partial
 * push is finished by pushing again.
 */
export function JiraPushPanel({ projectId, plan, canPush }: { projectId: number; plan: ProjectPlan; canPush: boolean }) {
  const { push } = usePlanMutations(projectId);
  const qc = useQueryClient();
  const running = plan.push_status === "running";
  const wasRunning = useRef(running);
  useEffect(() => {
    // Tasks now carry Jira keys and sprints belong to the board: refresh the project.
    if (wasRunning.current && !running) qc.invalidateQueries({ queryKey: ["projects", projectId] });
    wasRunning.current = running;
  }, [running, projectId, qc]);

  const failed = plan.push_log.filter((e) => e.result === "failed").length;
  const label = plan.push_status === "none" ? "Push to Jira"
    : plan.push_status === "done" ? "Push again" : running ? "Pushing…" : "Retry push";

  return (
    <div className="rounded-lg border bg-card">
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium">Jira</div>
          <p className="text-xs text-muted-foreground">
            {plan.push_blocker ?? (
              plan.push_status === "done" ? `Pushed ${formatDateTime(plan.pushed_at)}. The next Jira sync takes these issues over; requirement links and milestones stay attached.`
              : plan.push_status === "partial" ? `${failed} item(s) failed — fix the cause and push again; what's already in Jira is skipped.`
              : running ? "Creating versions, then epics and stories, then sprints…"
              : `Creates a version per milestone, the epics and stories (with points and fix versions)${plan.push_sprints ? " and the sprints on the board" : " — sprints are skipped: the Jira integration has no board_id"}.`
            )}
          </p>
        </div>
        {canPush && plan.push_status !== "done" ? (
          <Button size="sm" disabled={running || !!plan.push_blocker || push.isPending} onClick={() => push.mutate()}>
            {running ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />} {label}
          </Button>
        ) : null}
      </div>
      {plan.push_status === "failed" && plan.push_error ? (
        <div className="px-4 pb-3"><ErrorAlert message={`Push failed: ${plan.push_error}`} /></div>
      ) : null}
      {plan.push_log.length ? (
        <div className="max-h-96 overflow-auto border-t">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-20">Item</TableHead>
                <TableHead>Name</TableHead>
                <TableHead className="w-28">Jira</TableHead>
                <TableHead className="w-36">Result</TableHead>
                <TableHead>Note</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {plan.push_log.map((e) => (
                <TableRow key={`${e.kind}-${e.local_id}`}>
                  <TableCell className="text-xs capitalize text-muted-foreground">{e.kind}</TableCell>
                  <TableCell className="text-sm">{e.name}</TableCell>
                  <TableCell className="font-mono text-xs whitespace-nowrap">{e.key ?? "—"}</TableCell>
                  <TableCell><StatusBadge variant={RESULT[e.result].variant} label={RESULT[e.result].label} /></TableCell>
                  <TableCell className="text-xs text-muted-foreground">{e.note ?? ""}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : null}
    </div>
  );
}
