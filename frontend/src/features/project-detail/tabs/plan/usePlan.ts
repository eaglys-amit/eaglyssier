import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api, ApiError } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import type { PlanDraft, ProjectBrief, ProjectPlan, Risk, RiskCategory, RiskStatus } from "@/types/api";

export function usePlan(projectId: number) {
  return useQuery({
    queryKey: qk.plan(projectId),
    queryFn: () => api.get<ProjectPlan>(`/projects/${projectId}/plan`),
    refetchInterval: (q) =>
      q.state.data?.status === "running" || q.state.data?.push_status === "running" ? 3000 : false,
  });
}

const fail = (fallback: string) => (err: ApiError) => toast.error(err.detail || fallback);

export function usePlanMutations(projectId: number) {
  const qc = useQueryClient();
  const set = (plan: ProjectPlan) => qc.setQueryData(qk.plan(projectId), plan);

  return {
    generate: useMutation({
      mutationFn: (instructions: string) =>
        api.post<ProjectPlan>(`/projects/${projectId}/plan/generate`, { instructions: instructions || null }),
      onSuccess: (p) => {
        set(p);
        toast.success("Drafting the plan — this can take a few minutes");
      },
      onError: fail("Could not start the plan"),
    }),
    save: useMutation({
      mutationFn: (draft: PlanDraft) => api.put<ProjectPlan>(`/projects/${projectId}/plan/draft`, draft),
      onSuccess: (p) => {
        set(p);
        toast.success("Plan saved and rescheduled");
      },
      onError: fail("Could not save the plan"),
    }),
    accept: useMutation({
      mutationFn: () => api.post<ProjectPlan>(`/projects/${projectId}/plan/accept`),
      onSuccess: (p) => {
        set(p);
        // Sprints, milestones, tasks, deliverables and risks all changed.
        qc.invalidateQueries({ queryKey: ["projects", projectId] });
        toast.success("Plan accepted — sprints, milestones, epics and stories are on the board");
      },
      onError: fail("Could not accept the plan"),
    }),
    push: useMutation({
      mutationFn: () => api.post<ProjectPlan>(`/projects/${projectId}/plan/push`),
      onSuccess: (p) => {
        set(p);
        toast.success("Pushing to Jira…");
      },
      onError: fail("Could not start the push"),
    }),
    /** The planning window lives on the brief; changing it reschedules the plan. */
    saveWindow: useMutation({
      mutationFn: (body: Partial<ProjectBrief>) => api.put<ProjectBrief>(`/projects/${projectId}/brief`, body),
      onSuccess: (b) => {
        qc.setQueryData(qk.brief(projectId), b);
        qc.invalidateQueries({ queryKey: qk.plan(projectId) });
      },
      onError: fail("Could not save the planning window"),
    }),
  };
}

export function useRisks(projectId: number) {
  return useQuery({
    queryKey: qk.risks(projectId),
    queryFn: () => api.get<Risk[]>(`/projects/${projectId}/risks`),
  });
}

export interface RiskInput {
  title: string;
  description: string | null;
  category: RiskCategory | null;
  likelihood: number;
  impact: number;
  owner_member_id: number | null;
  mitigation: string | null;
  status: RiskStatus;
}

export function useRiskMutations(projectId: number) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: qk.risks(projectId) });
  return {
    create: useMutation({
      mutationFn: (body: RiskInput) => api.post<Risk>(`/projects/${projectId}/risks`, body),
      onSuccess: (r) => {
        refresh();
        toast.success(`${r.key} added`);
      },
      onError: fail("Could not add the risk"),
    }),
    update: useMutation({
      mutationFn: ({ id, ...body }: Partial<RiskInput> & { id: number }) =>
        api.patch<Risk>(`/risks/${id}`, body),
      onSuccess: refresh,
      onError: fail("Could not update the risk"),
    }),
    remove: useMutation({
      mutationFn: (id: number) => api.delete(`/risks/${id}`),
      onSuccess: refresh,
      onError: fail("Could not delete the risk"),
    }),
  };
}
