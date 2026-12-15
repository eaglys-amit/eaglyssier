export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** "just now", "5m ago", "3h ago", "2d ago"; a date beyond a month. */
export function formatRelative(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  const mins = Math.round((Date.now() - d.getTime()) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days <= 30) return `${days}d ago`;
  return formatDate(value);
}

export function shortSha(sha: string): string {
  return sha.slice(0, 8);
}

export function formatNumber(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString();
}

/** Story points for display: one decimal, dropping a trailing .0. */
export function formatPoints(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return Number(n.toFixed(1)).toString();
}

/**
 * Display handle for a task. Mirrors app.services.tasks.task_label: locally
 * created tasks have no Jira key, so they show as '#<id>'.
 */
export function taskLabel(task: { id: number; external_key: string | null }): string {
  return task.external_key || `#${task.id}`;
}

/** Human-readable byte size: 1.4 MB, 812 kB, 96 B. */
export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n < 1000) return `${n} B`;
  if (n < 1_000_000) return `${Math.round(n / 1000)} kB`;
  return `${(n / 1_000_000).toFixed(1)} MB`;
}
