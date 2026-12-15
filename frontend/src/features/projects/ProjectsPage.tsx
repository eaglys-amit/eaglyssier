import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderKanban, Info, Plus, X } from "lucide-react";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { BrandLink } from "@/components/layout/BrandLink";
import { PageHeader } from "@/components/layout/PageHeader";
import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { UserMenu } from "@/features/auth/UserMenu";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useAccess } from "@/lib/permissions";
import { qk } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import type { Portfolio, PortfolioProject, ProjectDetail, ProjectListItem } from "@/types/api";

import { HEALTH, ProjectCard } from "./ProjectCard";

function NewProjectDialog() {
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const create = useMutation({
    mutationFn: (body: { name: string; key: string; description: string }) =>
      api.post<ProjectDetail>("/projects", {
        name: body.name,
        key: body.key || null,
        description: body.description || null,
      }),
    onSuccess: (project) => {
      qc.invalidateQueries({ queryKey: qk.projects });
      qc.invalidateQueries({ queryKey: qk.portfolio });
      toast.success(`Project “${project.name}” created`);
      setOpen(false);
      navigate(`/projects/${project.id}`);
    },
    onError: (err: ApiError) => toast.error(err.detail || "Could not create project"),
  });

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm">
          <Plus className="size-4" /> New project
        </Button>
      </DialogTrigger>
      <DialogContent>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const fd = new FormData(e.currentTarget);
            create.mutate({
              name: String(fd.get("name") ?? "").trim(),
              key: String(fd.get("key") ?? "").trim(),
              description: String(fd.get("description") ?? "").trim(),
            });
          }}
        >
          <DialogHeader>
            <DialogTitle>New project</DialogTitle>
            <DialogDescription>
              Create a project, then connect Jira/GitHub/GitLab under its Integrations section.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 py-4">
            <div className="grid gap-2">
              <Label htmlFor="name">Name</Label>
              <Input id="name" name="name" required placeholder="Payments Platform" />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="key">Key (optional)</Label>
              <Input id="key" name="key" placeholder="PAY" />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="description">Description (optional)</Label>
              <Textarea id="description" name="description" rows={3} />
            </div>
          </div>
          <DialogFooter>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? "Creating…" : "Create project"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/**
 * The deck's filters. Each is also a headline count, so the strip reads as the
 * portfolio summary first and a filter second. Kept in the URL (?health=) so a
 * filtered view can be shared.
 */
const FILTERS = [
  { key: "red", label: "Off track", test: (p: PortfolioProject) => p.health === "red" },
  { key: "amber", label: "Needs attention", test: (p: PortfolioProject) => p.health === "amber" },
  { key: "green", label: "On track", test: (p: PortfolioProject) => p.health === "green" },
  {
    key: "milestones-off",
    label: "Milestones off track",
    count: (p: PortfolioProject) =>
      (p.milestones_by_health.off_track ?? 0) + (p.milestones_by_health.overdue ?? 0),
  },
  {
    key: "milestones-risk",
    label: "Milestones at risk",
    count: (p: PortfolioProject) => p.milestones_by_health.at_risk ?? 0,
  },
] as const satisfies ReadonlyArray<{
  key: string;
  label: string;
  test?: (p: PortfolioProject) => boolean;
  count?: (p: PortfolioProject) => number;
}>;

type FilterKey = (typeof FILTERS)[number]["key"];

/** Projects counted by a tile, and the number the tile shows. */
function tally(f: (typeof FILTERS)[number], rows: PortfolioProject[]) {
  if ("test" in f) {
    const hit = rows.filter(f.test);
    return { hit, value: hit.length };
  }
  const hit = rows.filter((p) => f.count(p) > 0);
  return { hit, value: rows.reduce((n, p) => n + f.count(p), 0) };
}

const METHOD_NOTE =
  "Milestones are on track when at least 70% of simulated futures make the target, at risk " +
  "from 30%, off track below. Health turns amber for at-risk milestones, sprint scope growth " +
  "over 10%, recent velocity below 80% of the average, or no sync for a week; red for " +
  "off-track or overdue milestones, or scope growth over 25%.";

/**
 * Every project the user can see, as a deck of cards, worst health first.
 *
 * This page used to be two: a bare project list and a separate portfolio of
 * delivery health. They listed the same projects, so they're one now. The list
 * comes from /projects and paints at once; the health numbers come from
 * /portfolio, which runs a forecast per project, and fill the cards in when it
 * lands — so the slow half never holds up getting into a project.
 */
export function ProjectsPage() {
  const qc = useQueryClient();
  // Creating and deleting projects is admin-only; everyone else sees the
  // projects they are a member of.
  const { isAdmin } = useAccess();
  const [params, setParams] = useSearchParams();
  const filter = FILTERS.find((f) => f.key === params.get("health"))?.key as FilterKey | undefined;

  const { data: projects, isPending } = useQuery({
    queryKey: qk.projects,
    queryFn: () => api.get<ProjectListItem[]>("/projects"),
  });
  const portfolio = useQuery({
    queryKey: qk.portfolio,
    queryFn: () => api.get<Portfolio>("/portfolio"),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/projects/${id}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: qk.projects });
      qc.invalidateQueries({ queryKey: qk.portfolio });
      toast.success("Project deleted");
    },
    onError: (err: ApiError) => toast.error(err.detail || "Could not delete project"),
  });

  const rows = portfolio.data?.projects ?? [];
  const byId = new Map(rows.map((p) => [p.id, p]));
  // undefined while loading (card shows a skeleton), null if it failed or the
  // project is newer than the portfolio payload.
  const healthOf = (id: number): PortfolioProject | null | undefined =>
    portfolio.isPending ? undefined : (byId.get(id) ?? null);

  const tiles = FILTERS.map((f) => ({ ...f, ...tally(f, rows) }));
  const active = tiles.find((t) => t.key === filter);
  const shown = new Set(active?.hit.map((p) => p.id));

  // Worst first once health is known; by name until then (the list is already
  // name-ordered from the server).
  const deck = [...(projects ?? [])]
    .filter((p) => !active || shown.has(p.id))
    .sort((a, b) => {
      const ha = byId.get(a.id);
      const hb = byId.get(b.id);
      if (!ha || !hb) return 0;
      return HEALTH[ha.health].order - HEALTH[hb.health].order || a.name.localeCompare(b.name);
    });

  const setFilter = (key: FilterKey | undefined) => {
    const next = new URLSearchParams(params);
    if (key) next.set("health", key);
    else next.delete("health");
    setParams(next, { replace: true });
  };

  return (
    <>
      <PageHeader
        leading={<BrandLink />}
        title="Projects"
        description="Delivery health across your projects, from Jira, GitHub, and GitLab data."
        actions={
          <>
            {isAdmin && projects?.length ? <NewProjectDialog /> : null}
            <UserMenu />
            <ThemeToggle />
          </>
        }
      />
      <div className="space-y-4 p-6">
        {isPending ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-72 rounded-xl" />
            ))}
          </div>
        ) : !projects?.length ? (
          <EmptyState
            icon={FolderKanban}
            title="No projects yet"
            hint={
              isAdmin
                ? "Create your first project to start syncing sprints, tasks, and repositories."
                : "You haven't been added to a project yet. Ask a project manager or an admin."
            }
            action={isAdmin ? <NewProjectDialog /> : undefined}
          />
        ) : (
          <>
            {/* Summary tiles, doubling as filters. */}
            <div className="flex items-start gap-2">
              <div className="grid flex-1 grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                {tiles.map((t) => {
                  const on = t.key === filter;
                  return (
                    <button
                      key={t.key}
                      type="button"
                      aria-pressed={on}
                      disabled={portfolio.isPending || (!t.value && !on)}
                      onClick={() => setFilter(on ? undefined : t.key)}
                      className={cn(
                        "rounded-lg border bg-card px-3 py-2.5 text-left transition-colors",
                        "enabled:hover:border-primary/40 enabled:hover:bg-accent/40 disabled:cursor-default",
                        on && "border-primary bg-primary/5 ring-1 ring-primary",
                      )}
                    >
                      <div className="text-xs text-muted-foreground">{t.label}</div>
                      <div className="mt-0.5 font-mono text-lg font-semibold tabular-nums tracking-tight">
                        {portfolio.isPending ? (
                          <Skeleton className="my-1 h-5 w-6" />
                        ) : portfolio.isError ? (
                          "—"
                        ) : (
                          t.value
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
              <TooltipProvider delayDuration={200}>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button variant="ghost" size="icon" className="size-8 text-muted-foreground">
                      <Info className="size-4" />
                      <span className="sr-only">How health is judged</span>
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent side="left" className="max-w-80">
                    {METHOD_NOTE}
                    {portfolio.data ? ` As of ${formatDateTime(portfolio.data.generated_at)}.` : null}
                  </TooltipContent>
                </Tooltip>
              </TooltipProvider>
            </div>

            {portfolio.isError ? (
              <p className="text-xs text-destructive">
                Couldn't load delivery health; showing the project list only.
              </p>
            ) : null}

            {active ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                Showing {deck.length} of {projects.length} projects · {active.label}
                <Button variant="ghost" size="sm" className="h-7 px-2" onClick={() => setFilter(undefined)}>
                  <X className="size-3.5" /> Clear
                </Button>
              </div>
            ) : null}

            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {deck.map((p) => (
                <ProjectCard
                  key={p.id}
                  project={p}
                  health={healthOf(p.id)}
                  isAdmin={isAdmin}
                  onDelete={(id) => remove.mutate(id)}
                />
              ))}
            </div>
          </>
        )}
      </div>
    </>
  );
}
