import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api, ApiError } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import type { ProjectBrief, ProjectDoc, ProjectDocDetail } from "@/types/api";

// Poll while the AI drafts it, or while its approved text is read into its spec.
const drafting = (d?: ProjectDoc) =>
  d?.gen_status === "queued" || d?.gen_status === "running" || d?.spec_extract_status === "running";

export function useBrief(projectId: number) {
  return useQuery({
    queryKey: qk.brief(projectId),
    queryFn: () => api.get<ProjectBrief>(`/projects/${projectId}/brief`),
  });
}

export function useProjectDocList(projectId: number) {
  return useQuery({
    queryKey: qk.projectDocs(projectId),
    queryFn: () => api.get<ProjectDoc[]>(`/projects/${projectId}/docs`),
    refetchInterval: (q) => (q.state.data?.some(drafting) ? 2000 : false),
  });
}

export function useProjectDoc(docId: number | null) {
  return useQuery({
    queryKey: qk.projectDoc(docId ?? 0),
    queryFn: () => api.get<ProjectDocDetail>(`/project-docs/${docId}`),
    enabled: docId !== null,
    refetchInterval: (q) => (drafting(q.state.data) ? 2000 : false),
  });
}

/** Every write on the Project docs view, with one refresh rule. */
export function useProjectDocMutations(projectId: number) {
  const qc = useQueryClient();
  const refresh = (detail?: ProjectDocDetail) => {
    qc.invalidateQueries({ queryKey: qk.projectDocs(projectId) });
    if (detail) qc.setQueryData(qk.projectDoc(detail.id), detail);
  };
  const fail = (fallback: string) => (err: ApiError) => toast.error(err.detail || fallback);

  return {
    saveBrief: useMutation({
      mutationFn: (body: Partial<ProjectBrief>) =>
        api.put<ProjectBrief>(`/projects/${projectId}/brief`, body),
      onSuccess: (b) => {
        qc.setQueryData(qk.brief(projectId), b);
        toast.success("Brief saved");
      },
      onError: fail("Could not save the brief"),
    }),
    save: useMutation({
      mutationFn: ({ id, markdown, baseRev }: { id: number; markdown: string; baseRev: number }) =>
        api.put<ProjectDocDetail>(`/project-docs/${id}/content`, { markdown, base_rev: baseRev }),
      onSuccess: (d) => {
        refresh(d);
        toast.success("Saved");
      },
      onError: fail("Could not save the document"),
    }),
    draft: useMutation({
      mutationFn: ({ id, instructions }: { id: number; instructions: string }) =>
        api.post<ProjectDocDetail>(`/project-docs/${id}/draft`, {
          instructions: instructions || null,
          reference_file_ids: [],
        }),
      onSuccess: (d) => {
        refresh(d);
        toast.success("Drafting with AI — this can take a minute or two");
      },
      onError: fail("Could not start the draft"),
    }),
    draftAll: useMutation({
      mutationFn: () => api.post<ProjectDoc[]>(`/projects/${projectId}/docs/draft-all`),
      onSuccess: (list) => {
        qc.setQueryData(qk.projectDocs(projectId), list);
        toast.success("Drafting the unwritten documents in order — BRD first");
      },
      onError: fail("Could not start drafting"),
    }),
    submit: useMutation({
      mutationFn: (id: number) => api.post<ProjectDocDetail>(`/project-docs/${id}/submit`),
      onSuccess: (d) => {
        refresh(d);
        toast.success("Submitted for review");
      },
      onError: fail("Could not submit"),
    }),
    approve: useMutation({
      mutationFn: ({ id, note }: { id: number; note: string }) =>
        api.post<ProjectDocDetail>(`/project-docs/${id}/approve`, { note: note || null }),
      onSuccess: (d) => {
        refresh(d);
        // BRD/PRD/SRS approvals (re)write their spec.
        qc.invalidateQueries({ queryKey: qk.specs(projectId) });
        toast.success(
          d.spec_id
            ? `Approved as version ${d.approved_version} — reading its requirements into Specs`
            : `Approved as version ${d.approved_version}`,
        );
      },
      onError: fail("Could not approve"),
    }),
  };
}
