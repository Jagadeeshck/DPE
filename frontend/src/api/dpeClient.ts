import { ApiError } from "./client";
import type { DpeClient } from "./client";
import { createOperations } from "./generated/operations";
import type { OperationDef } from "./generated/operations";
import type {
  AnomalyJob,
  AuthRealm,
  LocalUser,
  RoleMapping,
  Check,
  ApiErrorBody,
  DeliveryRun,
  Environment,
  GatewayResult,
  LineageGraph,
  LogEntry,
  MetricSeries,
  ObservabilityStatus,
  ObservedResource,
  QualityResult,
  SecurityFinding,
  StreamStat,
  TraceSummary,
} from "./types";

const API_URL = import.meta.env.VITE_DPE_API_URL || "http://localhost:8000";

/**
 * Fetch implementation of DpeClient. The bearer token lives in memory, never in storage.
 * Operations in docs/contracts/rest-api-v1.yaml go through the generated, typed functions (`api`).
 * Screens also use list endpoints the contract does not have yet. Those use `req` and are marked as assumptions
 * in DpeClient.
 */
export function createDpeClient(baseUrl: string = API_URL): DpeClient {
  let token: string | null = null;
  async function send<T>(path: string, method: string, body: BodyInit | undefined, headers: Record<string, string>) {
    const h: Record<string, string> = { Accept: "application/json", ...headers };
    if (token) h.Authorization = `Bearer ${token}`;
    const response = await fetch(`${baseUrl}${path}`, { method, headers: h, body });
    if (!response.ok) {
      let errBody: Partial<ApiErrorBody> = {};
      try {
        errBody = (await response.json()) as Partial<ApiErrorBody>;
      } catch {
        /* non-JSON error body */
      }
      // The /v1/auth routes wrap the error as {detail: {code, message}}.
      const detail = (errBody as { detail?: unknown }).detail;
      const inner = detail && typeof detail === "object" ? (detail as Partial<ApiErrorBody>) : errBody;
      throw new ApiError(response.status, inner.code ?? `http_${response.status}`, inner.message);
    }
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }
  const enc = encodeURIComponent;
  async function req<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
    const json = init.body !== undefined;
    return send<T>(path, init.method ?? "GET", json ? JSON.stringify(init.body) : undefined, json ? { "Content-Type": "application/json" } : {});
  }
  const put = <T>(path: string, body: unknown) => req<T>(path, { method: "PUT", body });
  const del = (path: string) => req<void>(path, { method: "DELETE" });
  const post = <T>(path: string, body: unknown) => req<T>(path, { method: "POST", body });
  /** Transport for the generated operation functions: fills path parameters, query and JSON body. */
  const api = createOperations(<T>(op: OperationDef, args: { path?: object; query?: object; body?: unknown }) => {
    const values = (args.path ?? {}) as Record<string, string>;
    const path = op.path.replace(/\{([^}]+)\}/g, (_m, name: string) => enc(values[name] ?? ""));
    const query = Object.entries((args.query ?? {}) as Record<string, unknown>)
      .filter(([, v]) => v !== undefined && v !== "")
      .map(([k, v]) => `${enc(k)}=${enc(String(v))}`);
    return req<T>(`${path}${query.length ? `?${query.join("&")}` : ""}`, { method: op.method.toUpperCase(), body: args.body });
  });
  /**
   * The contract types some responses loosely (`data: unknown`, open objects). Screens use the narrower shapes in
   * types.ts. Requests stay checked against the contract. Only the response type is narrowed here.
   */
  const as = <T>(p: Promise<unknown>) => p as Promise<T>;
  /**
   * Monitor reads return documents of the observability backend, not the screen shapes (contract 1.12.0). These
   * adapters read a field by its dotted name (flat or nested) and fill the shapes the screens use.
   */
  type Doc = Record<string, unknown>;
  const pick = (doc: Doc, dotted: string): unknown => {
    if (dotted in doc) return doc[dotted];
    let node: unknown = doc;
    for (const part of dotted.split(".")) {
      if (typeof node !== "object" || node === null || !(part in node)) return undefined;
      node = (node as Doc)[part];
    }
    return node;
  };
  const text = (doc: Doc, ...names: string[]): string => {
    for (const n of names) {
      const v = pick(doc, n);
      if (v !== undefined && v !== null && v !== "") return String(v);
    }
    return "";
  };
  const num = (doc: Doc, ...names: string[]): number => Number(text(doc, ...names)) || 0;
  const gateway = async <A, B>(p: Promise<unknown>, map: (data: A) => B): Promise<GatewayResult<B>> => {
    const r = (await p) as GatewayResult<A>;
    return { observability_status: r.observability_status, data: r.data == null ? undefined : map(r.data) };
  };
  const docs = (d: { points?: Doc[]; items?: Doc[] }): Doc[] => d.points ?? d.items ?? [];
  /** Delivery runs and security findings come back as a GatewayResult of documents. Screens take the list. */
  const deliveryRuns = async (p: Promise<unknown>): Promise<DeliveryRun[]> =>
    ((await p) as GatewayResult<Doc[]>).data?.map((d) => ({
      id: text(d, "run_id"),
      pipeline: text(d, "pipeline", "source"),
      status: text(d, "status"),
      started_at: text(d, "started_at"),
      error: text(d, "error") || undefined,
    })) ?? [];
  const findings = async (p: Promise<unknown>): Promise<SecurityFinding[]> =>
    ((await p) as GatewayResult<Doc[]>).data?.map((d) => ({
      id: `${text(d, "rule_id")}:${text(d, "location")}`,
      severity: text(d, "severity"),
      title: text(d, "title"),
      resource_id: text(d, "resource_id") || undefined,
    })) ?? [];
  /** Resources have `component_type` and no health. Health is read for all of them in one call and merged in. */
  const observedResources = async (environmentId?: string): Promise<GatewayResult<ObservedResource[]>> => {
    const r = (await api.listObservedResources({ query: { environment_id: environmentId } })) as GatewayResult<Doc[]>;
    if (!r.data) return { observability_status: r.observability_status };
    const list = r.data.map((d) => ({
      id: text(d, "id"),
      name: text(d, "name"),
      type: text(d, "component_type", "type") as ObservedResource["type"],
      environment_id: text(d, "environment_id") || undefined,
    }));
    if (!list.length) return { observability_status: r.observability_status, data: list };
    const ids = list.map((x) => `resource_id=${enc(x.id)}`).join("&");
    const h = await req<GatewayResult<Array<{ resource_id?: string }>>>(`/v1/observability/health?${ids}`).catch(() => null);
    const byId = new Map((h?.data ?? []).map((x) => [x.resource_id, x]));
    return {
      observability_status: r.observability_status,
      data: list.map((x) => ({ ...x, health: byId.get(x.id) as ObservedResource["health"] })),
    };
  };
  // Contract 1.5.0: verify endpoints may also return 202 (queued, no body) in job-queue mode. The screens still
  // expect the synchronous Check; handling the pending state is a follow-up.
  const upload = <T>(path: string, form: FormData) => send<T>(path, "POST", form, {});
  return {
    setToken: (t) => {
      token = t;
    },
    getMe: () => api.getMe(),
    listProviders: () => api.listProviders(),
    /** Not in the contract yet. Move to the generated `api` after `npm run generate:api` once it lands. */
    getObservabilityStatus: () => req<ObservabilityStatus>("/v1/observability/status"),
    createProject: (name) => api.createProject({ body: { name } }),
    createEnvironment: (input) => api.createEnvironment({ body: input }),
    validateBlueprint: (input) => api.validateBlueprint({ body: input }),
    createBlueprintVersion: (input) => api.createBlueprintVersion({ body: input }),
    planDeployment: (blueprintId, blueprintVersion) =>
      api.planDeployment({ body: { blueprint_id: blueprintId, blueprint_version: blueprintVersion } }),
    getDeployment: (id) => api.getDeployment({ path: { id } }),
    getDeploymentLogs: (id, afterSeq) => api.getDeploymentLogs({ path: { id }, query: { after_seq: afterSeq } }),
    approveDeployment: (id, comment) => api.approveDeployment({ path: { id }, body: { comment } }),
    rejectDeployment: (id, comment) => api.rejectDeployment({ path: { id }, body: { comment } }),
    listObservedResources: (environmentId) => observedResources(environmentId),
    listIncidents: (state) => api.listIncidents({ query: { state } }),
    listEnvironments: () => as<Environment[]>(api.listEnvironments()),
    listDeployments: () => req("/v1/deployments"),
    listAccounts: () => req("/v1/accounts"),
    verifyAccount: (id) => as<Check>(api.verifyAccount({ path: { id } })),
    putStateBackend: (environmentId, input) => api.putStateBackend({ path: { id: environmentId }, body: input }),
    verifyStateBackend: (id) => as<Check>(api.verifyStateBackend({ path: { id } })),
    listSecurityFindings: () => findings(api.listSecurityFindings()),
    getMetrics: (resourceId, metric, r) =>
      gateway<{ points?: Doc[] }, MetricSeries>(
        api.getMetrics({ query: { resource_id: resourceId, metric, from: r?.from, to: r?.to } }),
        (d) => {
          const points = docs(d).map((x) => ({ ts: text(x, "@timestamp", "ts"), value: num(x, "value") }));
          return {
            metric,
            unit: text(docs(d)[0] ?? {}, "unit") || undefined,
            source: text(docs(d)[0] ?? {}, "dpe.component") || "dataobs",
            observed_at: points[points.length - 1]?.ts ?? "",
            points,
          };
        },
      ),
    getLogs: (resourceId, r) =>
      gateway<{ items?: Doc[] }, LogEntry[]>(
        api.getLogs({ query: { resource_id: resourceId, from: r?.from, to: r?.to } }),
        (d) =>
          docs(d).map((x) => ({
            ts: text(x, "@timestamp", "ts"),
            level: text(x, "log.level", "level"),
            message: text(x, "message"),
          })),
      ),
    getTraces: (resourceId, r) =>
      gateway<{ items?: Doc[] }, TraceSummary[]>(
        api.getTraces({ query: { resource_id: resourceId, from: r?.from, to: r?.to } }),
        (d) =>
          docs(d).map((x) => ({
            trace_id: text(x, "trace.id", "trace_id"),
            name: text(x, "span.name", "transaction.name", "name"),
            duration_ms: num(x, "duration_ms", "event.duration"),
            status: text(x, "event.outcome", "status"),
            ts: text(x, "@timestamp", "ts"),
          })),
      ),
    getStreams: (r) => as<GatewayResult<StreamStat[]>>(api.getStreams({ query: { from: r?.from, to: r?.to } })),
    getQuality: (r) => as<GatewayResult<QualityResult[]>>(api.getQuality({ query: { from: r?.from, to: r?.to } })),
    getLineage: () => as<GatewayResult<LineageGraph>>(api.getLineage()),
    registerResource: (input) => post("/v1/observability/resources", input),
    listDeliveryRuns: () => deliveryRuns(api.listDeliveryRuns()),
    getDora: (r) => api.getDora({ query: { from: r?.from, to: r?.to } }),
    listSlos: () => api.listSlos(),
    listAnomalyJobs: () => as<AnomalyJob[]>(api.listAnomalyJobs()),
    getAlertZeroMetrics: (r) => api.getAlertZeroMetrics({ query: { from: r?.from, to: r?.to } }),
    listOncallSchedules: () => req("/v1/oncall/schedules"),
    listStandingApprovals: () => req("/v1/standing-approvals"),
    createStandingApproval: (input) => api.createStandingApproval({ body: input }),
    listHandovers: () => api.listHandovers(),
    analyzeIncident: (id) => api.analyzeIncident({ path: { id } }),
    proposeRemediations: (id) => api.proposeRemediations({ path: { id } }),
    createChangeRequest: (input) => api.createChangeRequest({ body: input }),
    listChangeRequests: () => req("/v1/change-requests"),
    getChangeRequest: (id) => api.getChangeRequest({ path: { id } }),
    getEvidence: (id) => api.getEvidence({ path: { id } }),
    buildImplementationPackage: (id) => api.buildImplementationPackage({ path: { id } }),
    getImplementationPackage: (id) => api.getImplementationPackage({ path: { id }, query: { format: "json" } }),
    createChangeTicket: (id, ticketRef) =>
      api.createChangeTicket({ path: { id }, body: ticketRef ? { ticket_ref: ticketRef } : {} }),
    breakGlass: (id, reason) => api.breakGlass({ path: { id }, body: { reason } }),
    getGovernanceProfile: (environmentId) => api.getGovernanceProfile({ path: { environment_id: environmentId } }),
    putGovernanceProfile: (environmentId, profile) =>
      api.putGovernanceProfile({ path: { environment_id: environmentId }, body: profile }),
    getPromotionPath: (projectId) => api.getPromotionPath({ path: { id: projectId } }),
    putPromotionPath: (projectId, path) => api.putPromotionPath({ path: { id: projectId }, body: path }),
    listFreezes: () => req("/v1/freezes"),
    createFreeze: (input) => api.createFreeze({ body: input }),
    listDriftFindings: () => req("/v1/drift/findings"),
    listConnections: () => req("/v1/connections"),
    createConnection: (input) => api.createConnection({ body: input }),
    verifyConnection: (id) => as<Check>(api.verifyConnection({ path: { id } })),
    createAccount: (input) => api.createAccount({ body: input }),
    listPolicies: () => api.listPolicies(),
    getUsage: () => api.getUsage(),
    listConnectors: () => api.listConnectors(),
    listConnectorPlugins: () => req("/v1/connector-plugins"),
    installConnectorPlugin: (pkg, signature) => {
      const form = new FormData();
      form.append("package", pkg);
      form.append("signature", signature);
      return upload("/v1/connector-plugins", form);
    },
    listAccessRequests: () => api.listAccessRequests(),
    createAccessRequest: (input) => api.createAccessRequest({ body: input }),
    getAccessRequest: (id) => api.getAccessRequest({ path: { id } }),
    approveAccessRequest: (id, comment) => api.approveAccessRequest({ path: { id }, body: { comment } }),
    rejectAccessRequest: (id, comment) => api.rejectAccessRequest({ path: { id }, body: { comment } }),
    revokeAccessRequest: (id) => api.revokeAccessRequest({ path: { id } }),
    listAccessGrants: () => api.listAccessGrants(),
    // Auth realms: the contract paths land with FEAT-004, so these use the raw transport for now.
    authDiscover: ({ email, tenant }) =>
      req(`/v1/auth/discover?${[email ? `email=${enc(email)}` : "", tenant ? `tenant=${enc(tenant)}` : ""].filter(Boolean).join("&")}`),
    authLogin: (input) => post("/v1/auth/login", input),
    authRefresh: (refreshToken) => post("/v1/auth/refresh", { refresh_token: refreshToken }),
    authLogout: (refreshToken) => post("/v1/auth/logout", { refresh_token: refreshToken }),
    mfaEnroll: (mfaToken) => post("/v1/auth/mfa/enroll", mfaToken ? { mfa_token: mfaToken } : {}),
    mfaVerify: (input) => post("/v1/auth/mfa/verify", input),
    mfaStatus: () => req("/v1/auth/mfa/status"),
    mfaDisable: (input) => post("/v1/auth/mfa/disable", input),
    listRealms: async () => (await req<{ items: AuthRealm[] }>("/v1/auth/realms")).items,
    createRealm: (input) => post("/v1/auth/realms", input),
    updateRealm: (id, input) => put(`/v1/auth/realms/${enc(id)}`, input),
    deleteRealm: (id) => del(`/v1/auth/realms/${enc(id)}`),
    testRealm: (id, t) => post(`/v1/auth/realms/${enc(id)}/test`, t ? { token: t } : {}),
    orderRealms: async (ids) => (await put<{ items: AuthRealm[] }>("/v1/auth/realms/order", { ids })).items,
    listRoleMappings: async () => (await req<{ items: RoleMapping[] }>("/v1/auth/role-mappings")).items,
    createRoleMapping: (input) => post("/v1/auth/role-mappings", input),
    updateRoleMapping: (id, input) => put(`/v1/auth/role-mappings/${enc(id)}`, input),
    deleteRoleMapping: (id) => del(`/v1/auth/role-mappings/${enc(id)}`),
    previewRoleMappings: (input) => post("/v1/auth/role-mappings/preview", input),
    listLocalUsers: async () => (await req<{ items: LocalUser[] }>("/v1/auth/users")).items,
    createLocalUser: (input) => post("/v1/auth/users", input),
    updateLocalUser: (id, input) => put(`/v1/auth/users/${enc(id)}`, input),
    deleteLocalUser: (id) => del(`/v1/auth/users/${enc(id)}`),
    unlockLocalUser: (id) => post(`/v1/auth/users/${enc(id)}/unlock`, {}),
    listAuditEvents: (resourceType) => api.listAuditEvents({ query: { resource_type: resourceType } }),
  };
}

export const dpeClient: DpeClient = createDpeClient();
