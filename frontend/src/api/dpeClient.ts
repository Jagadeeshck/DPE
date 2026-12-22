import { ApiError } from "./client";
import type { DpeClient } from "./client";
import type { ApiErrorBody } from "./types";

const API_URL = import.meta.env.VITE_DPE_API_URL || "http://localhost:8000";

/** Fetch implementation of DpeClient. The bearer token lives in memory, never in storage. */
export function createDpeClient(baseUrl: string = API_URL): DpeClient {
  let token: string | null = null;

  async function req<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (init.body !== undefined) headers["Content-Type"] = "application/json";
    if (token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(`${baseUrl}${path}`, {
      method: init.method ?? "GET",
      headers,
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
    if (!response.ok) {
      let body: Partial<ApiErrorBody> = {};
      try {
        body = (await response.json()) as Partial<ApiErrorBody>;
      } catch {
        /* non-JSON error body */
      }
      throw new ApiError(response.status, body.code ?? `http_${response.status}`, body.message);
    }
    return (await response.json()) as T;
  }
  async function upload<T>(path: string, form: FormData): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(`${baseUrl}${path}`, { method: "POST", headers, body: form });
    if (!response.ok) {
      let body: Partial<ApiErrorBody> = {};
      try {
        body = (await response.json()) as Partial<ApiErrorBody>;
      } catch {
        /* non-JSON error body */
      }
      throw new ApiError(response.status, body.code ?? `http_${response.status}`, body.message);
    }
    return (await response.json()) as T;
  }
  const post = <T>(path: string, body: unknown) => req<T>(path, { method: "POST", body });
  const enc = encodeURIComponent;
  const range = (r: { from?: string; to?: string } | undefined) =>
    [r?.from ? `from=${enc(r.from)}` : "", r?.to ? `to=${enc(r.to)}` : ""].filter(Boolean);
  const query = (...parts: string[]) => (parts.filter(Boolean).length ? `?${parts.filter(Boolean).join("&")}` : "");

  return {
    setToken: (t) => {
      token = t;
    },
    getMe: () => req("/v1/me"),
    listProviders: () => req("/v1/providers"),
    createProject: (name) => post("/v1/projects", { name }),
    createEnvironment: (input) => post("/v1/environments", input),
    validateBlueprint: (input) => post("/v1/blueprints/validate", input),
    createBlueprintVersion: (input) => post("/v1/blueprints", input),
    planDeployment: (blueprintId, blueprintVersion) =>
      post("/v1/deployments/plan", { blueprint_id: blueprintId, blueprint_version: blueprintVersion }),
    getDeployment: (id) => req(`/v1/deployments/${enc(id)}`),
    getDeploymentLogs: (id, afterSeq) =>
      req(`/v1/deployments/${enc(id)}/logs${afterSeq === undefined ? "" : `?after_seq=${afterSeq}`}`),
    approveDeployment: (id, comment) => post(`/v1/deployments/${enc(id)}/approve`, { comment }),
    rejectDeployment: (id, comment) => post(`/v1/deployments/${enc(id)}/reject`, { comment }),
    listObservedResources: (environmentId) =>
      req(`/v1/observability/resources${environmentId ? `?environment_id=${enc(environmentId)}` : ""}`),
    listIncidents: (state) => req(`/v1/incidents${state ? `?state=${enc(state)}` : ""}`),
    listEnvironments: () => req("/v1/environments"),
    listDeployments: () => req("/v1/deployments"),
    listAccounts: () => req("/v1/accounts"),
    verifyAccount: (id) => post(`/v1/accounts/${enc(id)}/verify`, {}),
    putStateBackend: (environmentId, input) =>
      req(`/v1/environments/${enc(environmentId)}/state-backend`, { method: "PUT", body: input }),
    verifyStateBackend: (id) => post(`/v1/state-backends/${enc(id)}/verify`, {}),
    listSecurityFindings: () => req("/v1/security/findings"),
    getMetrics: (resourceId, metric, r) =>
      req(`/v1/observability/metrics${query(`resource_id=${enc(resourceId)}`, `metric=${enc(metric)}`, ...range(r))}`),
    getLogs: (resourceId, r) => req(`/v1/observability/logs${query(`resource_id=${enc(resourceId)}`, ...range(r))}`),
    getTraces: (resourceId, r) =>
      req(`/v1/observability/traces${query(resourceId ? `resource_id=${enc(resourceId)}` : "", ...range(r))}`),
    getStreams: (r) => req(`/v1/observability/streams${query(...range(r))}`),
    getQuality: (r) => req(`/v1/observability/quality${query(...range(r))}`),
    getLineage: () => req("/v1/observability/lineage"),
    registerResource: (input) => post("/v1/observability/resources", input),
    listDeliveryRuns: () => req("/v1/delivery/runs"),
    getDora: (r) => req(`/v1/delivery/dora${query(...range(r))}`),
    listSlos: () => req("/v1/slos"),
    listAnomalyJobs: () => req("/v1/anomaly-jobs"),
    getAlertZeroMetrics: (r) => req(`/v1/alerts/zero-metrics${query(...range(r))}`),
    listOncallSchedules: () => req("/v1/oncall/schedules"),
    listStandingApprovals: () => req("/v1/standing-approvals"),
    createStandingApproval: (input) => post("/v1/standing-approvals", input),
    listHandovers: () => req("/v1/nightshift/handovers"),
    analyzeIncident: (id) => post(`/v1/incidents/${enc(id)}/analyze`, {}),
    proposeRemediations: (id) => post(`/v1/incidents/${enc(id)}/remediations`, {}),
    createChangeRequest: (input) => post("/v1/change-requests", input),
    listChangeRequests: () => req("/v1/change-requests"),
    getChangeRequest: (id) => req(`/v1/change-requests/${enc(id)}`),
    getEvidence: (id) => req(`/v1/change-requests/${enc(id)}/evidence`),
    buildImplementationPackage: (id) => post(`/v1/change-requests/${enc(id)}/package`, {}),
    getImplementationPackage: (id) => req(`/v1/change-requests/${enc(id)}/package?format=json`),
    createChangeTicket: (id, ticketRef) =>
      post(`/v1/change-requests/${enc(id)}/ticket`, ticketRef ? { ticket_ref: ticketRef } : {}),
    breakGlass: (id, reason) => post(`/v1/change-requests/${enc(id)}/break-glass`, { reason }),
    getGovernanceProfile: (environmentId) => req(`/v1/governance/profiles/${enc(environmentId)}`),
    putGovernanceProfile: (environmentId, profile) =>
      req(`/v1/governance/profiles/${enc(environmentId)}`, { method: "PUT", body: profile }),
    getPromotionPath: (projectId) => req(`/v1/projects/${enc(projectId)}/promotion-path`),
    putPromotionPath: (projectId, path) =>
      req(`/v1/projects/${enc(projectId)}/promotion-path`, { method: "PUT", body: path }),
    listFreezes: () => req("/v1/freezes"),
    createFreeze: (input) => post("/v1/freezes", input),
    listDriftFindings: () => req("/v1/drift/findings"),
    listConnections: () => req("/v1/connections"),
    createConnection: (input) => post("/v1/connections", input),
    verifyConnection: (id) => post(`/v1/connections/${enc(id)}/verify`, {}),
    createAccount: (input) => post("/v1/accounts", input),
    listPolicies: () => req("/v1/policies"),
    getUsage: () => req("/v1/usage"),
    listConnectors: () => req("/v1/connectors"),
    listConnectorPlugins: () => req("/v1/connector-plugins"),
    installConnectorPlugin: (pkg, signature) => {
      const form = new FormData();
      form.append("package", pkg);
      form.append("signature", signature);
      return upload("/v1/connector-plugins", form);
    },
    listAccessRequests: () => req("/v1/access-requests"),
    createAccessRequest: (input) => post("/v1/access-requests", input),
    getAccessRequest: (id) => req(`/v1/access-requests/${enc(id)}`),
    approveAccessRequest: (id, comment) => post(`/v1/access-requests/${enc(id)}/approve`, { comment }),
    rejectAccessRequest: (id, comment) => post(`/v1/access-requests/${enc(id)}/reject`, { comment }),
    revokeAccessRequest: (id) => post(`/v1/access-requests/${enc(id)}/revoke`, {}),
    listAccessGrants: () => req("/v1/access-grants"),
    listAuditEvents: (resourceType) =>
      req(`/v1/audit/events${resourceType ? `?resource_type=${enc(resourceType)}` : ""}`),
  };
}

export const dpeClient: DpeClient = createDpeClient();
