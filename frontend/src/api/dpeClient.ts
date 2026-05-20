import type { DeploymentResponse, ValidationResponse } from "./types";

const API_URL = import.meta.env.VITE_DPE_API_URL || "http://localhost:8000";
const API_TOKEN = import.meta.env.VITE_DPE_API_TOKEN;

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (API_TOKEN) {
    headers.Authorization = `Bearer ${API_TOKEN}`;
  }
  const response = await fetch(`${API_URL}${path}`, {
    headers: {
      ...headers,
      ...(init?.headers as Record<string, string> | undefined),
    },
    ...init,
  });
  if (!response.ok) throw new Error(`API request failed: ${response.status}`);
  return response.json();
}

export const dpeClient = {
  createProject: (payload: { name: string; description?: string }) =>
    req<{ id: string }>("/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  validateBlueprint: (config: Record<string, unknown>) =>
    req<ValidationResponse>("/blueprints/validate", {
      method: "POST",
      body: JSON.stringify({ config }),
    }),
  createPlan: (projectId: string, config: Record<string, unknown>) =>
    req<DeploymentResponse>("/deployments/plan", {
      method: "POST",
      body: JSON.stringify({ project_id: projectId, config }),
    }),
  createApply: (
    projectId: string,
    planDeploymentId: string,
    config: Record<string, unknown>,
  ) =>
    req<DeploymentResponse>("/deployments/apply", {
      method: "POST",
      body: JSON.stringify({
        project_id: projectId,
        plan_deployment_id: planDeploymentId,
        config,
      }),
    }),
  approveDeployment: (
    deploymentId: string,
    payload: { decided_by?: string; comment?: string },
  ) =>
    req<{ approval: { status: string } }>(
      `/deployments/${deploymentId}/approve`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  rejectDeployment: (
    deploymentId: string,
    payload: { decided_by?: string; comment?: string },
  ) =>
    req<{ approval: { status: string } }>(
      `/deployments/${deploymentId}/reject`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  getDeployment: (deploymentId: string) =>
    req<{ deployment: { status: string } }>(`/deployments/${deploymentId}`),
  getDeploymentLogs: (deploymentId: string) =>
    req<{ deployment_id: string; logs: string[] }>(
      `/deployments/${deploymentId}/logs`,
    ),
};
