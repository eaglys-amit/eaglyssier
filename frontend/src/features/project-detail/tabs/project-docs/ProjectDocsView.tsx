import { ClipboardPen, FileText } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { SectionPanel } from "@/components/shared/SectionPanel";
import { TableSkeleton } from "@/components/shared/TableSkeleton";
import { cn } from "@/lib/utils";
import type { ProjectDoc } from "@/types/api";

import { BriefForm } from "./BriefForm";
import { docStatusBadge } from "./doc-status";
import { ProjectDocPane } from "./ProjectDocPane";
import { useProjectDocList } from "./useProjectDocs";

/**
 * Left: the brief, then the lifecycle documents in drafting order. Right: the
 * brief form, or the selected document. `?doc=<kind>` picks; none = the brief.
 */
export function ProjectDocsView({ projectId }: { projectId: number }) {
  const [params, setParams] = useSearchParams();
  // Unsaved edits in the open document: switching away asks first.
  const [dirty, setDirty] = useState(false);
  const { data: docs, isPending } = useProjectDocList(projectId);
  const kind = params.get("doc");
  const active = docs?.find((d) => d.kind === kind) ?? null;
  const select = (next: string | null) => {
    if (dirty && !window.confirm("You have unsaved edits in this document. Discard them?")) return;
    setDirty(false);
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (next === null) n.delete("doc");
      else n.set("doc", next);
      return n;
    }, { replace: true });
  };

  const row = (d: ProjectDoc) => (
    <button key={d.id} type="button" onClick={() => select(d.kind)}
            className={cn("block w-full px-3 py-2.5 text-left", active?.id === d.id ? "bg-accent" : "hover:bg-accent/50")}>
      <div className="flex items-center gap-2">
        <FileText className="size-4 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{d.title}</span>
      </div>
      <div className="mt-1 pl-6">{docStatusBadge(d)}</div>
    </button>
  );

  return (
    <div className="grid gap-4 lg:h-full lg:grid-cols-[20rem_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)]">
      <div className="min-w-0 lg:min-h-0">
        <SectionPanel title="Project documents" flush className="max-lg:h-auto max-lg:max-h-[28rem]"
                      subtitle={<span className="text-xs text-muted-foreground">Drafted in order, each from the ones before it.</span>}>
          <div className="divide-y">
            <button type="button" onClick={() => select(null)}
                    className={cn("flex w-full items-center gap-2 px-3 py-2.5 text-left",
                      active === null ? "bg-accent" : "hover:bg-accent/50")}>
              <ClipboardPen className="size-4 text-muted-foreground" />
              <span className="text-sm font-medium">Brief</span>
            </button>
            {isPending ? <div className="p-3"><TableSkeleton rows={4} /></div> : (docs ?? []).map(row)}
          </div>
        </SectionPanel>
      </div>
      <div className="min-w-0 lg:min-h-0">
        {active ? (
          <ProjectDocPane key={active.id} projectId={projectId} docId={active.id} onDirtyChange={setDirty} />
        ) : (
          <BriefForm projectId={projectId} />
        )}
      </div>
    </div>
  );
}
