import { ArrowLeft, PanelLeftClose, PanelLeftOpen, ScanSearch, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";

import { BrandLink } from "@/components/layout/BrandLink";
import { ThemeToggle } from "@/components/layout/ThemeToggle";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { UserMenu } from "@/features/auth/UserMenu";
import { useAccess } from "@/lib/permissions";
import { cn } from "@/lib/utils";
import type { ProjectDetail } from "@/types/api";

import { PROJECT_SETTINGS, settingsCap } from "@/features/project-detail/settings-nav";
import { DEFAULT_TAB } from "@/features/project-detail/tabs-nav";

const ITEM_CLASS =
  "flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm font-medium transition-colors";
const ACTIVE_CLASS = "bg-sidebar-accent text-sidebar-accent-foreground";
const IDLE_CLASS =
  "text-muted-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground";
const GROUP_LABEL_CLASS =
  "px-2 pb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground/70";

const STORAGE_KEY = "eaglyssier.sidebar.collapsed";

/**
 * Whether the project sidebar is folded down to its icon rail. Remembered per
 * browser, since it's a reading preference rather than anything about the
 * project; storage can be blocked, so every access is guarded.
 */
function useSidebarCollapsed() {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return window.localStorage.getItem(STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });

  const toggle = useCallback(() => {
    setCollapsed((c) => {
      const next = !c;
      try {
        window.localStorage.setItem(STORAGE_KEY, next ? "1" : "0");
      } catch {
        /* preference just won't persist */
      }
      return next;
    });
  }, []);

  // Ctrl/⌘+B, the usual sidebar shortcut. Skipped while typing so it can't
  // steal a bold shortcut from an editor or a keystroke from the terminal.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== "b" || !(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
      const t = e.target as HTMLElement | null;
      if (t?.closest("input, textarea, select, [contenteditable=''], [contenteditable='true'], .xterm")) return;
      e.preventDefault();
      toggle();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);

  return [collapsed, toggle] as const;
}

/** A label shown beside the rail only while collapsed — expanded, the text is right there. */
function RailTip({ show, label, children }: { show: boolean; label: string; children: ReactNode }) {
  if (!show) return <>{children}</>;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side="right" sideOffset={8}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

function NavItem({
  to,
  icon: Icon,
  label,
  active,
  collapsed,
}: {
  to: string;
  icon: LucideIcon;
  label: string;
  /** Forced state; when omitted, the item is active on its own path or below. */
  active?: boolean;
  collapsed: boolean;
}) {
  // A plain string className, not NavLink's function form: collapsed, the link
  // sits inside a Radix TooltipTrigger (asChild), whose Slot joins classNames as
  // strings and would stringify the function, dropping every style.
  const pathname = useLocation().pathname;
  const isActive = active ?? (pathname === to || pathname.startsWith(`${to}/`));
  const className = cn(
    ITEM_CLASS,
    // Collapsed: the same 32px square as the footer's icon buttons, so the
    // whole rail reads as one column of identical targets.
    collapsed && "size-8 justify-center p-0",
    isActive ? ACTIVE_CLASS : IDLE_CLASS,
  );
  return (
    <li>
      <RailTip show={collapsed} label={label}>
        <Link
          to={to}
          className={className}
          aria-current={isActive ? "page" : undefined}
          aria-label={collapsed ? label : undefined}
        >
          <Icon className="size-4 shrink-0" />
          {collapsed ? null : <span className="truncate">{label}</span>}
        </Link>
      </RailTip>
    </li>
  );
}

/**
 * The sidebar a project brings with it: who you are looking at, the analysis
 * views, and the setup behind them.
 *
 * Analyzer is one item rather than ten because its ten views are the tab strip
 * in the content column; the sidebar only has to get you back into them from a
 * setup section. The setup sections, by contrast, are things you configure once
 * and return to, not views you flip between while reading a report.
 *
 * It folds down to an icon rail (toggle at the foot, or Ctrl/⌘+B) to give wide
 * views like the Work Timeline and Data the room; labels move into tooltips there.
 */
export function ProjectSidebar({
  projectId,
  project,
}: {
  projectId: number;
  project: ProjectDetail | undefined;
}) {
  // Analyzer covers every tab, so it can't lean on NavLink's exact-path match:
  // it is active whenever the URL isn't one of the setup sections.
  const section = useLocation().pathname.split("/")[3] ?? "";
  const analyzerActive = !PROJECT_SETTINGS.some((s) => s.key === section);
  const access = useAccess(projectId);
  const [collapsed, toggle] = useSidebarCollapsed();
  const ToggleIcon = collapsed ? PanelLeftOpen : PanelLeftClose;
  const toggleLabel = collapsed ? "Expand sidebar" : "Collapse sidebar";

  return (
    <TooltipProvider delayDuration={200}>
      <aside
        data-chrome
        data-collapsed={collapsed}
        className={cn(
          "sticky top-0 flex h-screen shrink-0 flex-col overflow-hidden border-r bg-sidebar text-sidebar-foreground transition-[width] duration-200 ease-out",
          collapsed ? "w-14" : "w-56",
        )}
      >
        {/* h-13 + border-b matches the tab strip, so the two line up across the seam. */}
        <div className="flex h-13 shrink-0 items-center border-b px-3">
          <BrandLink compact={collapsed} />
        </div>

        {/* Which project everything below belongs to. The arrow is the way back
            out to the list, since the mark above goes home instead.

            h-13 again: this block sits against the tab's own title bar the way
            the one above sits against the tab strip, so both seams line up. */}
        <div
          className={cn(
            "flex h-13 shrink-0 items-center gap-2 border-b px-3",
          )}
        >
          <RailTip show={collapsed} label={project ? `${project.name} · All projects` : "All projects"}>
            <Link
              to="/projects"
              title={collapsed ? undefined : "All projects"}
              className={cn(
                "shrink-0 rounded-md text-muted-foreground transition-colors hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
                collapsed ? "flex size-8 items-center justify-center" : "-ml-1 p-1",
              )}
            >
              <ArrowLeft className="size-4" />
              <span className="sr-only">All projects</span>
            </Link>
          </RailTip>
          {collapsed ? null : (
            // Name and key share this column, so they start on the same edge.
            <div className="flex min-w-0 flex-1 flex-col items-start gap-0.5">
              <span className="w-full truncate text-sm font-semibold tracking-tight">
                {project?.name ?? "…"}
              </span>
              {project?.key ? (
                <Badge variant="secondary" className="max-w-full truncate">
                  {project.key}
                </Badge>
              ) : null}
            </div>
          )}
        </div>

        <nav className={cn("flex-1 overflow-y-auto overflow-x-hidden py-2", collapsed ? "space-y-1 px-3" : "space-y-6 px-3")}>
          <div>
            {/* Collapsed, a hairline stands in for the group heading. */}
            {collapsed ? null : <div className={GROUP_LABEL_CLASS}>Analysis</div>}
            <ul className={collapsed ? "space-y-1" : "space-y-0.5"}>
              <NavItem
                to={`/projects/${projectId}/${DEFAULT_TAB}`}
                icon={ScanSearch}
                label="Analyzer"
                active={analyzerActive}
                collapsed={collapsed}
              />
            </ul>
          </div>

          <div className={cn(collapsed && "border-t pt-1")}>
            {collapsed ? null : <div className={GROUP_LABEL_CLASS}>Setup</div>}
            <ul className={collapsed ? "space-y-1" : "space-y-0.5"}>
              {PROJECT_SETTINGS.filter((s) => access.can(settingsCap(s.key))).map((s) => (
                <NavItem
                  key={s.key}
                  to={`/projects/${projectId}/${s.key}`}
                  icon={s.icon}
                  label={s.label}
                  collapsed={collapsed}
                />
              ))}
            </ul>
          </div>
        </nav>

        {/* The fold control is the first child and stays pinned bottom-left in
            both states (px-3 on a 56px rail leaves exactly its 32px), so it never
            moves under the cursor. Collapsed, the column is reversed: account
            and theme stack above it instead of sitting to its right. */}
        <div
          className={cn(
            "flex gap-1 border-t px-3 py-2.5",
            collapsed ? "flex-col-reverse items-start" : "items-center",
          )}
        >
          <RailTip show label={`${toggleLabel} (Ctrl+B)`}>
            <Button
              variant="ghost"
              size="icon"
              className="size-8 text-muted-foreground"
              onClick={toggle}
              aria-label={toggleLabel}
              aria-expanded={!collapsed}
            >
              <ToggleIcon className="size-4" />
            </Button>
          </RailTip>
          <div className={cn("flex items-center gap-1", collapsed ? "flex-col" : "ml-auto")}>
            <UserMenu projectId={projectId} />
            <ThemeToggle />
          </div>
        </div>
      </aside>
    </TooltipProvider>
  );
}
