import { StatusBadge } from "@/components/shared/StatusBadge";
import type { ProjectDoc } from "@/types/api";

/** Empty / Drafting / Draft / In review / Approved vN / Unapproved changes. */
export function docStatusBadge(doc: ProjectDoc) {
  if (doc.gen_status === "running") return <StatusBadge variant="running" label="Drafting" spinning />;
  if (doc.gen_status === "queued") return <StatusBadge variant="running" label="Queued" />;
  if (!doc.has_content) return <StatusBadge variant="neutral" label="Empty" />;
  if (doc.status === "approved") {
    return doc.unapproved_changes
      ? <StatusBadge variant="warning" label={`v${doc.approved_version} · unapproved changes`} />
      : <StatusBadge variant="success" label={`Approved v${doc.approved_version}`} />;
  }
  if (doc.status === "in_review") return <StatusBadge variant="accent" label="In review" />;
  return <StatusBadge variant="neutral" label="Draft" />;
}
