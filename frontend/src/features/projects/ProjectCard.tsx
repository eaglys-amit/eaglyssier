import { ArrowDownRight, ArrowUpRight, MoreHorizontal, Plug, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { milestoneHealthBadge, StatusBadge } from "@/components/shared/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { formatDate, formatDateTime, formatPoints, formatRelative } from "@/lib/format";
import { ROLE_LABELS } from "@/lib/permissions";
import { cn } from "@/lib/utils";
import type { PortfolioHealth, PortfolioProject, ProjectListItem } from "@/types/api";

import { Sparkline } from "./Sparkline";

export const HEALTH: Record<
  PortfolioHealth,
  {
    label: string;
    variant: "success" | "warning" | "failed" | "neutral";
    order: number;
    /** The card's top edge, so health reads before anything else. */
    edge: string;
  }
> = {
  red: { label: "Off track", variant: "failed", order: 0, edge: "border-t-destructive" },
  amber: { label: "Needs attention", variant: "warning", order: 1, edge: "border-t-warning" },
  green: { label: "On track", variant: "success", order: 2, edge: "border-t-success" },
  unknown: { label: "No data", variant: "neutral", order: 3, edge: "border-t-border" },
};

// Reasons shown under the title; the rest collapse into a count.
const REASONS_SHOWN = 2;

function pct(n: number): string {
  return `${Math.round(n * 100)}%`;
}

function Bar({ value }: { value: number }) {
  return (
    <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
      <div
        className="h-full rounded-full bg-primary"
        style={{ width: `${Math.max(0, Math.min(1, value)) * 100}%` }}
      />
    </div>
  );
}

/** One labelled line of the card body: a fixed label column, then the value. */
function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[4.5rem_1fr] items-start gap-3 text-sm">
      <div className="pt-px text-xs text-muted-foreground">{label}</div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

function Muted({ children }: { children: ReactNode }) {
  return <span className="text-xs text-muted-foreground">{children}</span>;
}

function SprintRow({ p }: { p: PortfolioProject }) {
  const s = p.active_sprint;
  if (!s) return <Muted>No active sprint</Muted>;
  const scope = s.scope_change;
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-2">
        <span className="max-w-[45%] truncate">{s.name}</span>
        <Bar value={s.progress} />
        <span className="font-mono text-xs tabular-nums text-muted-foreground">
          {formatPoints(s.completed_points)}/{formatPoints(s.total_points)}
        </span>
      </div>
      {scope != null && scope !== 0 ? (
        <div
          className={cn(
            "text-xs",
            scope > 0.25 ? "text-destructive" : scope > 0.1 ? "text-warning" : "text-muted-foreground",
          )}
        >
          Scope {scope > 0 ? "+" : ""}
          {pct(scope)} since start
        </div>
      ) : null}
    </div>
  );
}

function VelocityRow({ p }: { p: PortfolioProject }) {
  const trend = p.velocity_trend;
  return (
    <div className="flex items-center gap-2">
      <Sparkline values={p.velocity_series.map((v) => v.completed_points)} />
      <span className="font-mono text-xs tabular-nums">{formatPoints(p.velocity_rolling3)} pts</span>
      {trend != null ? (
        <span
          className={cn(
            "flex items-center gap-0.5 text-xs",
            trend < 0.8 ? "text-warning" : "text-muted-foreground",
          )}
        >
          {trend >= 1 ? <ArrowUpRight className="size-3" /> : <ArrowDownRight className="size-3" />}
          {pct(trend)} of avg
        </span>
      ) : (
        <Muted>rolling 3</Muted>
      )}
    </div>
  );
}

function MilestoneRow({ p }: { p: PortfolioProject }) {
  const m = p.next_milestone;
  if (!m) return <Muted>No open milestones</Muted>;
  const forecast = m.forecast_date
    ? m.forecast_p85 && m.forecast_p85 !== m.forecast_date
      ? `Likely ${formatDate(m.forecast_date)} – ${formatDate(m.forecast_p85)}`
      : `Forecast ${formatDate(m.forecast_date)}`
    : null;
  return (
    <div className="space-y-1">
      <Link
        to={`/projects/${p.id}/milestones`}
        className="relative z-10 line-clamp-1 hover:text-primary hover:underline"
      >
        {m.name}
      </Link>
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        {milestoneHealthBadge(m.health)}
        <span>Target {m.target_date ? formatDate(m.target_date) : "—"}</span>
        {m.on_time_probability !== null ? (
          <span>· {Math.round(m.on_time_probability * 100)}% likely</span>
        ) : null}
      </div>
      {forecast ? <div className="text-xs text-muted-foreground">{forecast}</div> : null}
    </div>
  );
}

function SpecRow({ p }: { p: PortfolioProject }) {
  const c = p.spec_coverage;
  if (!c || !c.total) return <Muted>No specs</Muted>;
  const done = Math.round((c.implemented / c.total) * 100);
  const unlinked = c.total - c.linked;
  return (
    <Link to={`/projects/${p.id}/specs`} className="relative z-10 block space-y-1 hover:underline">
      <div className="flex items-center gap-2">
        <Bar value={c.implemented / c.total} />
        <span className="font-mono text-xs tabular-nums">{done}%</span>
      </div>
      <div className="text-xs text-muted-foreground">
        {c.implemented}/{c.total} implemented · {c.verified} verified
        {unlinked ? <span className="text-warning"> · {unlinked} with no work</span> : null}
      </div>
    </Link>
  );
}

/** Body placeholder while the portfolio numbers are still being computed. */
function BodySkeleton() {
  return (
    <div className="space-y-3">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="grid grid-cols-[4.5rem_1fr] gap-3">
          <Skeleton className="h-3 w-12" />
          <Skeleton className="h-3" />
        </div>
      ))}
    </div>
  );
}

/** A project with nothing synced yet: say what to do instead of a stack of dashes. */
function NoDataBody({ projectId, canSetUp }: { projectId: number; canSetUp: boolean }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-2 py-4 text-center">
      <p className="text-sm text-muted-foreground">No sprint or milestone data yet.</p>
      {canSetUp ? (
        <Button asChild variant="outline" size="sm" className="relative z-10">
          <Link to={`/projects/${projectId}/integrations`}>
            <Plug className="size-4" /> Connect integrations
          </Link>
        </Button>
      ) : null}
    </div>
  );
}

function hasAnyData(p: PortfolioProject): boolean {
  return !!(
    p.active_sprint ||
    p.next_milestone ||
    p.velocity_series.length ||
    p.spec_coverage?.total ||
    p.last_synced_at
  );
}

/**
 * One project in the deck. The base facts (name, key, description, task count)
 * come from the project list and show at once; the delivery numbers come from
 * the slower portfolio payload and fill in when it lands — `health` is
 * undefined until then, null if it failed.
 *
 * The whole card opens the project: the title link stretches over it, and the
 * inner links (milestone, specs, menu) sit above that layer.
 */
export function ProjectCard({
  project,
  health,
  isAdmin,
  onDelete,
}: {
  project: ProjectListItem;
  health: PortfolioProject | null | undefined;
  isAdmin: boolean;
  onDelete: (id: number) => void;
}) {
  const h = health ? HEALTH[health.health] : null;
  const extra = (health?.health_reasons.length ?? 0) - REASONS_SHOWN;

  return (
    <article
      className={cn(
        // Hover tints the sides and bottom only, so the health edge stays put.
        "group relative flex flex-col rounded-xl border border-t-[3px] bg-card text-card-foreground shadow-sm transition-colors hover:border-x-primary/40 hover:border-b-primary/40",
        h ? h.edge : "border-t-border",
      )}
    >
      {/* Header: name, key, role, health. */}
      <div className="space-y-1.5 px-4 pt-4 pb-3">
        <div className="flex items-start gap-2">
          <Link
            to={`/projects/${project.id}`}
            className="min-w-0 flex-1 truncate font-semibold tracking-tight after:absolute after:inset-0 after:rounded-xl after:content-[''] group-hover:text-primary"
          >
            {project.name}
          </Link>
          {project.key ? (
            <Badge variant="secondary" className="shrink-0">
              {project.key}
            </Badge>
          ) : null}
          {h ? (
            <StatusBadge variant={h.variant} label={h.label} className="shrink-0" />
          ) : health === undefined ? (
            <Skeleton className="h-5 w-20 shrink-0 rounded-full" />
          ) : null}
        </div>
        {health && health.health_reasons.length ? (
          <p
            className="line-clamp-2 text-xs text-muted-foreground"
            title={health.health_reasons.join("\n")}
          >
            {health.role ? `${ROLE_LABELS[health.role]} · ` : null}
            {health.health_reasons.slice(0, REASONS_SHOWN).join("; ")}
            {extra > 0 ? ` (+${extra} more)` : null}
          </p>
        ) : project.description ? (
          <p className="line-clamp-2 text-xs text-muted-foreground">
            {health?.role ? `${ROLE_LABELS[health.role]} · ` : null}
            {project.description}
          </p>
        ) : health?.role ? (
          <p className="text-xs text-muted-foreground">{ROLE_LABELS[health.role]}</p>
        ) : null}
      </div>

      {/* Body: the delivery numbers. */}
      <div className="flex flex-1 flex-col gap-3 border-t px-4 py-3">
        {health === undefined ? (
          <BodySkeleton />
        ) : health === null ? (
          <Muted>Delivery health unavailable.</Muted>
        ) : !hasAnyData(health) ? (
          <NoDataBody projectId={project.id} canSetUp={isAdmin} />
        ) : (
          <>
            <Row label="Sprint">
              <SprintRow p={health} />
            </Row>
            <Row label="Velocity">
              <VelocityRow p={health} />
            </Row>
            <Row label="Next">
              <MilestoneRow p={health} />
            </Row>
            <Row label="Specs">
              <SpecRow p={health} />
            </Row>
          </>
        )}
      </div>

      {/* Footer: sync state, task count, admin menu. */}
      <div className="flex h-11 items-center gap-2 border-t px-4 text-xs text-muted-foreground">
        {health?.last_sync_failed ? (
          <span className="flex items-center gap-1 text-destructive">
            <TriangleAlert className="size-3" /> Last sync failed
          </span>
        ) : health ? (
          <span title={formatDateTime(health.last_synced_at)}>
            {health.last_synced_at ? `Synced ${formatRelative(health.last_synced_at)}` : "Never synced"}
          </span>
        ) : null}
        <span className="ml-auto font-mono tabular-nums">
          {project.task_count} {project.task_count === 1 ? "task" : "tasks"}
        </span>
        {isAdmin ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" className="relative z-10 -mr-2 size-8">
                <MoreHorizontal className="size-4" />
                <span className="sr-only">Project actions</span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <ConfirmDialog
                trigger={
                  <Button
                    variant="ghost"
                    size="sm"
                    className="w-full justify-start px-2 text-destructive hover:text-destructive"
                  >
                    Delete project
                  </Button>
                }
                title={`Delete “${project.name}”?`}
                description="This removes the project and all synced data (sprints, tasks, repos, reports). This cannot be undone."
                onConfirm={() => onDelete(project.id)}
              />
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>
    </article>
  );
}
