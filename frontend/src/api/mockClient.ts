import { ApiError } from "./client";
import { createMockAuth } from "./mockAuth";
import type { DpeClient } from "./client";
import type {
  AccessGrant,
  AccessRequest,
  ConnectorInfo,
  ConnectorPlugin,
  Account,
  AuditEvent,
  ChangeRequest,
  Connection,
  Membership,
  DriftFinding,
  Freeze,
  GovernanceProfile,
  ImplementationPackage,
  Policy,
  PromotionPath,
  Usage,
  AnomalyJob,
  DeliveryRun,
  GatewayResult,
  HandoverReport,
  LineageGraph,
  LogEntry,
  MetricSeries,
  OncallSchedule,
  QualityResult,
  RemediationAction,
  Slo,
  StandingApproval,
  StreamStat,
  TraceSummary,
  Approval,
  Blueprint,
  DeploymentRun,
  Environment,
  Incident,
  Me,
  PolicyResult,
  ObservedResource,
  Permission,
  ObservabilityStatus,
  ProviderInfo,
  Role,
  SecurityFinding,
  TenantStatus,
} from "./types";

export const MOCK_TENANT = "acme-demo";
const DEMO_PREFIX = "demo:";
const ROLES: Role[] = ["viewer", "builder", "approver", "admin"];

const PERMISSIONS: Record<Role, Permission[]> = {
  viewer: ["read"],
  builder: ["read", "write"],
  approver: ["read", "write", "approve"],
  admin: ["read", "write", "approve", "admin"],
};

/** gcp has no object_storage; azure has no search or observability. Tests use this to check disabling. */
export const MOCK_PROVIDERS: ProviderInfo[] = [
  {
    provider_id: "aws",
    contract_version: "1.0",
    validated: false,
    capabilities: [
      { component: "streaming", modes: ["managed", "self_managed"] },
      { component: "rdbms", modes: ["managed"] },
      { component: "search", modes: ["managed", "self_managed"] },
      { component: "object_storage", modes: ["managed"] },
      { component: "compute", modes: ["managed", "self_managed"] },
      { component: "observability", modes: ["managed"] },
    ],
  },
  {
    provider_id: "gcp",
    contract_version: "1.0",
    validated: false,
    capabilities: [
      { component: "streaming", modes: ["managed"] },
      { component: "rdbms", modes: ["managed"] },
      { component: "search", modes: ["self_managed"] },
      { component: "compute", modes: ["managed"] },
      { component: "observability", modes: ["managed"] },
    ],
  },
  {
    provider_id: "azure",
    contract_version: "1.0",
    validated: false,
    capabilities: [
      { component: "streaming", modes: ["managed"] },
      { component: "rdbms", modes: ["managed"] },
      { component: "object_storage", modes: ["managed"] },
      { component: "compute", modes: ["managed"] },
    ],
  },
];

/** Status for each backend. With Elasticsearch directly, quality, lineage and pipelines are off until DataObs. */
export function mockObservabilityStatus(backend: ObservabilityStatus["backend"]): ObservabilityStatus {
  const dataobs = backend === "dataobs";
  return {
    backend,
    version: "9.6.0",
    status: "ok",
    capabilities: { quality: dataobs, lineage: dataobs, pipelines: dataobs, slo: true, alerting: true, anomaly: true },
  };
}
type LicenseStatus = NonNullable<ObservabilityStatus["license"]>;
/** Bundled Elasticsearch status with the given license. A basic or expired license turns alerting, slo and anomaly off. */
export function mockBundledStatus(license: LicenseStatus): ObservabilityStatus {
  const reason = license.status === "expired" ? "license_expired" : license.type === "basic" ? "license_basic" : null;
  const paid = reason === null;
  return {
    ...mockObservabilityStatus("elasticsearch"),
    mode: "bundled",
    pilot_only: true,
    license,
    capabilities: { quality: false, lineage: false, pipelines: false, slo: paid, alerting: paid, anomaly: paid },
    capability_reasons: reason ? { slo: reason, alerting: reason, anomaly: reason } : {},
  };
}
/** Bundled status with an active trial that ends at `expiresAt`. */
export const mockTrialStatus = (expiresAt: string): ObservabilityStatus =>
  mockBundledStatus({ type: "trial", status: "active", expires_at: expiresAt });
/** Bundled status after the trial ended. */
export const mockExpiredStatus = (expiresAt: string): ObservabilityStatus =>
  mockBundledStatus({ type: "trial", status: "expired", expires_at: expiresAt });
/** Bundled status after the license fell back to basic. */
export const mockBasicStatus = (): ObservabilityStatus =>
  mockBundledStatus({ type: "basic", status: "active", expires_at: null });
const OBSERVED_AT = "2026-01-15T10:00:00Z";
const ev = (source: string, metric: string) => [{ source, observed_at: OBSERVED_AT, metric }];

export const MOCK_RESOURCES: ObservedResource[] = [
  { id: "res-kafka", environment_id: "env-dev", name: "orders-stream", type: "streaming", health: { state: "healthy", evidence: ev("dataobs", "broker_up") } },
  { id: "res-pg", environment_id: "env-dev", name: "billing-db", type: "rdbms", health: { state: "degraded", evidence: ev("dataobs", "replica_lag_seconds") } },
  { id: "res-es", environment_id: "env-dev", name: "search-prod", type: "search", health: { state: "unhealthy", evidence: ev("dataobs", "cluster_status") } },
  { id: "res-s3", environment_id: "env-dev", name: "lake-raw", type: "object_storage" },
];

const MOCK_INCIDENTS: Incident[] = [
  { id: "inc-1", severity: "high", title: "search-prod cluster red", state: "open", opened_at: OBSERVED_AT, resource_id: "res-es" },
  { id: "inc-2", severity: "low", title: "orders-stream consumer lag", state: "cleared", opened_at: OBSERVED_AT, cleared_at: "2026-01-15T11:00:00Z", resource_id: "res-kafka" },
];
export const MOCK_REMEDIATIONS: RemediationAction[] = [
  {
    id: "rem-1",
    incident_id: "inc-1",
    summary: "Add one data node to search-prod",
    blueprint_diff: { "components.search.node_count": { before: 3, after: 4 }, blueprint_version: 2, plan_run_id: "run-seed" },
    impact: "Adds about 180 USD per month. Rolling restart is not required.",
    risk: "low",
  },
];
const metricSeries = (resourceId: string, metric: string): MetricSeries => ({
  metric,
  unit: "count",
  source: "dataobs",
  observed_at: OBSERVED_AT,
  points: Array.from({ length: 12 }, (_, i) => ({
    ts: `2026-01-15T${String(i).padStart(2, "0")}:00:00Z`,
    value: (resourceId.length * 7 + i * 3) % 20,
  })),
});
const MOCK_LOGS: LogEntry[] = [
  { ts: OBSERVED_AT, level: "warn", message: "<b>cluster state changed to red</b>" },
  { ts: OBSERVED_AT, level: "info", message: "shard allocation retry scheduled" },
];
const MOCK_TRACES: TraceSummary[] = [
  { trace_id: "tr-1", name: "GET /search", duration_ms: 182, status: "ok", ts: OBSERVED_AT },
  { trace_id: "tr-2", name: "POST /index", duration_ms: 940, status: "error", ts: OBSERVED_AT },
];
const MOCK_STREAMS: StreamStat[] = [
  { resource_id: "res-kafka", stream: "orders", lag: 120, throughput_per_s: 540, source: "dataobs", observed_at: OBSERVED_AT },
];
const MOCK_QUALITY: QualityResult[] = [
  { id: "dq-1", resource_id: "res-pg", rule: "orders.not_null(customer_id)", status: "pass", source: "dataobs", observed_at: OBSERVED_AT },
  { id: "dq-2", resource_id: "res-pg", rule: "orders.unique(order_id)", status: "fail", source: "dataobs", observed_at: OBSERVED_AT },
];
const MOCK_LINEAGE: LineageGraph = {
  nodes: [
    { id: "res-kafka", label: "orders-stream", type: "streaming" },
    { id: "res-pg", label: "billing-db", type: "rdbms" },
    { id: "res-es", label: "search-prod", type: "search" },
  ],
  edges: [
    { from: "res-kafka", to: "res-pg" },
    { from: "res-pg", to: "res-es" },
  ],
};
const MOCK_DELIVERY_RUNS: DeliveryRun[] = [
  { id: "dr-1", pipeline: "build-and-test", status: "succeeded", started_at: OBSERVED_AT },
  { id: "dr-2", pipeline: "deploy-dev", status: "failed", started_at: OBSERVED_AT, error: "<script>alert(1)</script> terraform plan failed" },
];
const MOCK_SLOS: Slo[] = [
  { id: "slo-1", resource_id: "res-es", target: 0.99, window: "30d", indicator: "availability", attainment: 0.97, error_budget_remaining: 0.1, burn_rate: 2.4 },
];
const MOCK_ANOMALIES: AnomalyJob[] = [{ id: "an-1", name: "search latency", resource_id: "res-es", state: "started" }];
const MOCK_ONCALL: OncallSchedule[] = [
  { id: "oc-1", rotation: [{ user: "sre-1", from: "Mon", to: "Fri" }], escalation: ["sre-lead", "eng-manager"] },
];
const MOCK_HANDOVERS: HandoverReport[] = [
  {
    id: "ho-1",
    period_start: "2026-01-14T18:00:00Z",
    period_end: "2026-01-15T06:00:00Z",
    content: {
      incidents_handled: ["inc-2 cleared after consumer restart"],
      actions_taken: ["<img src=x onerror=alert(1)> restarted consumer"],
      open_incidents: ["inc-1"],
      pending_decisions: ["Scale search-prod"],
      notice: "Generated by the night shift runbook",
    },
  },
];

export const MOCK_ENVIRONMENTS: Environment[] = [
  { id: "env-dev", name: "dev", project_id: "proj-demo", provider_id: "aws", region: "us-east-1", account_id: "acct-1" },
  { id: "env-prod", name: "prod", project_id: "proj-demo", provider_id: "aws", region: "us-east-1", account_id: "acct-1", production: true },
];
export const MOCK_ACCOUNTS: Account[] = [
  { id: "acct-1", provider_id: "aws", external_id: "000000000001", connection_id: "conn-1", status: "verified", verified_at: OBSERVED_AT },
  { id: "acct-2", provider_id: "gcp", external_id: "demo-project-2", connection_id: "conn-2", status: "unverified" },
];
const MOCK_FINDINGS: SecurityFinding[] = [
  { id: "sec-1", severity: "medium", title: "Public access block not enforced on lake-raw", resource_id: "res-s3" },
];
const MOCK_POLICIES: PolicyResult[] = [
  { rule_id: "tags.required", severity: "blocking", passed: true },
  { rule_id: "network.private_default", severity: "blocking", passed: true },
  { rule_id: "cost.budget", severity: "warning", passed: false, message: "Estimate is above 80% of budget", remediation: "Reduce retention or pick a smaller tier." },
];
const planOutputs = () => ({ plan_summary: { add: 6, change: 1, destroy: 0 }, cost_estimate: { monthly: 1240, currency: "USD" } });
const MOCK_CONNECTIONS: Connection[] = [
  { id: "conn-1", provider_id: "aws", secret_ref: { backend: "aws_secrets_manager", name: "dpe/aws-role", scope: MOCK_TENANT }, status: "verified", verified_at: OBSERVED_AT },
  { id: "conn-2", provider_id: "gcp", secret_ref: { backend: "gcp_secret_manager", name: "dpe-gcp-wif", scope: MOCK_TENANT }, status: "unverified" },
];
const MOCK_CONNECTORS: ConnectorInfo[] = [
  {
    platform_id: "snowflake",
    contract_version: "1.0",
    capabilities: { access_modes: ["read", "write"], scope_types: ["database", "schema", "table"], auth_methods: ["key_pair", "oauth"] },
    data_owner: "data-owner@acme-demo.example",
  },
];
const MOCK_PLUGINS: ConnectorPlugin[] = [
  { id: "plug-1", platform_id: "snowflake", version: "1.0.0", signature_valid: true, installed_at: OBSERVED_AT },
  { id: "plug-2", platform_id: "legacy-warehouse", version: "0.3.1", signature_valid: false, installed_at: OBSERVED_AT },
];
/** Statements are secret-free. They name roles and objects only. */
export function mockPlanPreview(mode: "read" | "write", scope: Record<string, unknown>): string[] {
  const db = String(scope.database ?? "ANALYTICS");
  const schema = String(scope.schema ?? "PUBLIC");
  const role = "DPE_TENANT_ACME_DEMO";
  const base = [
    `GRANT USAGE ON DATABASE ${db} TO ROLE ${role};`,
    `GRANT USAGE ON SCHEMA ${db}.${schema} TO ROLE ${role};`,
    `GRANT SELECT ON ALL TABLES IN SCHEMA ${db}.${schema} TO ROLE ${role};`,
  ];
  return mode === "write" ? [...base, `GRANT INSERT, UPDATE ON ALL TABLES IN SCHEMA ${db}.${schema} TO ROLE ${role};`] : base;
}
const MOCK_ACCESS_REQUESTS: AccessRequest[] = [
  {
    id: "ar-1",
    platform_id: "snowflake",
    access_mode: "read",
    scope: { database: "ANALYTICS", schema: "PUBLIC" },
    justification: "Weekly sales reporting",
    duration: "P30D",
    requested_by: "builder@acme-demo.example",
    state: "pending_approval",
    policy_results: [{ rule_id: "connector.scope_allowed", severity: "blocking", passed: true, message: "Scope is within the tenant allow list" }],
    plan_preview: mockPlanPreview("read", { database: "ANALYTICS", schema: "PUBLIC" }),
    approvals: [],
  },
  {
    id: "ar-2",
    platform_id: "snowflake",
    access_mode: "write",
    scope: { database: "ANALYTICS", schema: "STAGING" },
    justification: "Load curated aggregates",
    duration: "P7D",
    requested_by: "builder@acme-demo.example",
    state: "pending_approval",
    policy_results: [{ rule_id: "connector.write_needs_owner", severity: "blocking", passed: false, message: "Write access needs data owner approval", remediation: "Ask data-owner@acme-demo.example to approve." }],
    plan_preview: mockPlanPreview("write", { database: "ANALYTICS", schema: "STAGING" }),
    approvals: [{ approver: "approver@acme-demo.example", kind: "tenant_approver", decision: "approved", comment: "Fine from our side" }],
  },
  {
    id: "ar-3",
    platform_id: "snowflake",
    access_mode: "read",
    scope: { database: "FINANCE", schema: "PUBLIC" },
    justification: "Quarter close checks",
    duration: "P90D",
    requested_by: "builder@acme-demo.example",
    state: "active",
    policy_results: [{ rule_id: "connector.scope_allowed", severity: "blocking", passed: true }],
    plan_preview: mockPlanPreview("read", { database: "FINANCE", schema: "PUBLIC" }),
    approvals: [{ approver: "approver@acme-demo.example", kind: "tenant_approver", decision: "approved" }],
    decided_at: OBSERVED_AT,
  },
  {
    id: "ar-4",
    platform_id: "snowflake",
    access_mode: "read",
    scope: { database: "MARKETING", schema: "PUBLIC" },
    justification: "Campaign analysis",
    duration: "P180D",
    requested_by: "builder@acme-demo.example",
    state: "review_due",
    policy_results: [{ rule_id: "connector.scope_allowed", severity: "blocking", passed: true }],
    plan_preview: mockPlanPreview("read", { database: "MARKETING", schema: "PUBLIC" }),
    approvals: [{ approver: "approver@acme-demo.example", kind: "tenant_approver", decision: "approved" }],
    decided_at: OBSERVED_AT,
  },
];
const MOCK_ACCESS_GRANTS: AccessGrant[] = [
  { id: "gr-1", request_id: "ar-3", platform_id: "snowflake", state: "active", granted_mode: "read", granted_scope: { database: "FINANCE", schema: "PUBLIC" }, expires_at: "2026-04-15T10:00:00Z", next_review_at: "2026-03-15T10:00:00Z" },
  { id: "gr-2", request_id: "ar-4", platform_id: "snowflake", state: "review_due", granted_mode: "read", granted_scope: { database: "MARKETING", schema: "PUBLIC" }, expires_at: "2026-07-15T10:00:00Z", next_review_at: "2026-01-10T10:00:00Z" },
];
const MOCK_TENANT_POLICIES: Policy[] = [
  { id: "tags.required", scope: "default", severity: "blocking", non_overridable: true, rule: { require_tags: ["dpe_tenant", "dpe_project", "dpe_environment"] } },
  { id: "network.private_default", scope: "default", severity: "blocking", non_overridable: true, rule: { public_access: false } },
  { id: "cost.budget", scope: "tenant", severity: "warning", rule: { max_monthly_usd: 2000 } },
];
const MOCK_DRIFT: DriftFinding[] = [
  { id: "drift-1", environment_id: "env-prod", resource: "aws_s3_bucket.lake_raw", summary: "Versioning was disabled outside DPE", detected_at: OBSERVED_AT },
];
const MOCK_USAGE: Usage = {
  records: [{ kind: "deployment_runs", quantity: 12, ts: OBSERVED_AT }],
  quotas: [
    { name: "environments", limit: 10, used: 2 },
    { name: "deployment_runs_per_month", limit: 200, used: 12 },
  ],
};
const MOCK_EVIDENCE_CONTENT = {
  plan_run_id: "run-seed",
  approvals: [{ approver: "approver@acme-demo.example", decision: "approved" }],
  policy_results: [{ rule_id: "tags.required", passed: true }],
};
export interface MockOptions {
  /** Gateway scenario for every /v1/observability/* read. Default "ok". */
  gateway?: "ok" | "degraded" | "unsupported_version";
  /** When true, approving a run requested by the same user fails with 409 separation_of_duties. */
  separationOfDuties?: boolean
  role?: Role;
  tenantStatus?: TenantStatus;
  /** Other tenants of the mock user, listed after the active tenant in GET /v1/me. Default none. */
  otherMemberships?: Membership[];
  /** When true the client starts with a session. Default false (signed out). */
  signedIn?: boolean;
  /** Observability backend in GET /v1/observability/status. Default "elasticsearch" (quality, lineage, pipelines off). */
  observabilityBackend?: ObservabilityStatus["backend"];
  /** Provider ids reported as `validated: true`. Default none (every provider is Preview). */
  validatedProviders?: string[];
}

export function createMockClient(options: MockOptions = {}): DpeClient {
  let role: Role = options.role ?? "admin";
  const tenantStatus: TenantStatus = options.tenantStatus ?? "active";
  let signedIn = options.signedIn ?? false;
  let seq = 0;
  const nextId = (p: string) => `${p}-${++seq}`;
  const runs = new Map<string, DeploymentRun & { polls: number; progress?: boolean }>();
  const environments = [...MOCK_ENVIRONMENTS];
  runs.set("run-seed", {
    id: "run-seed",
    action: "plan",
    status: "planned",
    blueprint_id: "bp-seed",
    blueprint_version: 1,
    requested_by: "builder@acme-demo.example",
    outputs: planOutputs(),
    policy_results: MOCK_POLICIES,
    polls: 0,
  });

  const standing: StandingApproval[] = [
    { id: "sa-seed", created_by: "admin@acme-demo.example", scope: { environment_ids: ["env-dev"] }, risk_ceiling: "low", expires_at: "2026-12-31T00:00:00Z", max_uses: 5, uses: 1 },
  ];
  const profiles = new Map<string, GovernanceProfile>([
    ["env-dev", { required_approvals: 0 }],
    ["env-prod", { required_approvals: 2, require_ticket: true, ticket_system: "servicenow", allow_standing_approvals: false, allowed_windows: [{ start: "2026-02-01T22:00:00Z", end: "2026-02-02T04:00:00Z" }] }],
  ]);
  const promotion = new Map<string, PromotionPath>([["proj-demo", { ordered_environment_ids: ["env-dev", "env-prod"] }]]);
  const freezes: Freeze[] = [{ environment_ids: ["env-prod"], start: "2026-12-20T00:00:00Z", end: "2027-01-02T00:00:00Z", reason: "Year end freeze" }];
  const changeRequests: ChangeRequest[] = [
    { id: "cr-1", environment_id: "env-prod", kind: "standard", state: "awaiting_approval", blueprint_version: 1, plan_run_id: "run-seed", unmet_conditions: ["approvals", "ticket"], evidence_ref: "ev-1", evidence_checksum: "sha256:9f2c" },
    { id: "cr-2", environment_id: "env-dev", kind: "standard", state: "applied", blueprint_version: 1, plan_run_id: "run-seed", ticket_ref: "CHG0010001", evidence_ref: "ev-2", evidence_checksum: "sha256:41ab" },
  ];
  const connections = [...MOCK_CONNECTIONS];
  const accounts = [...MOCK_ACCOUNTS];
  const accessRequests: AccessRequest[] = MOCK_ACCESS_REQUESTS.map((r) => ({ ...r, approvals: [...(r.approvals ?? [])] }));
  const accessGrants: AccessGrant[] = MOCK_ACCESS_GRANTS.map((g) => ({ ...g }));
  const plugins = [...MOCK_PLUGINS];
  const findRequest = (id: string) => {
    const r = accessRequests.find((a) => a.id === id);
    if (!r) throw new ApiError(404, "not_found");
    return r;
  };
  const findCr = (id: string) => {
    const cr = changeRequests.find((c) => c.id === id);
    if (!cr) throw new ApiError(404, "not_found");
    return cr;
  };
  const gateway = <T>(data: T | undefined): GatewayResult<T> => {
    const status = options.gateway ?? "ok";
    return status === "ok" ? { observability_status: "ok", data } : { observability_status: status };
  };
  const requireSession = () => {
    if (!signedIn) throw new ApiError(401, "unauthorized");
  };
  const requireWrite = (permission: Permission = "write") => {
    requireSession();
    if (tenantStatus === "suspended") throw new ApiError(403, "tenant_suspended", "Tenant is suspended");
    if (!PERMISSIONS[role].includes(permission)) throw new ApiError(403, "forbidden", "Role lacks permission");
  };

  const auth = createMockAuth(() => {
    requireSession();
    if (!PERMISSIONS[role].includes("admin")) throw new ApiError(403, "forbidden", "Role lacks permission");
  });
  return {
    ...auth,
    setToken: (token) => {
      if (token === null) {
        signedIn = false;
        return;
      }
      signedIn = true;
      if (token.startsWith(DEMO_PREFIX)) {
        const r = token.slice(DEMO_PREFIX.length) as Role;
        if (ROLES.includes(r)) role = r;
      }
    },
    getMe: async (): Promise<Me> => {
      requireSession();
      return {
        tenant_id: MOCK_TENANT,
        user_id: `${role}@acme-demo.example`,
        role,
        tenant_status: tenantStatus,
        permissions: PERMISSIONS[role],
        memberships: [
          { tenant_id: MOCK_TENANT, name: "Acme Demo", role, tenant_status: tenantStatus, oidc_issuer: null, oidc_client_id: null },
          ...(options.otherMemberships ?? []),
        ],
        refresh_interval: 15,
      };
    },
    listProviders: async () =>
      MOCK_PROVIDERS.map((p) => ({ ...p, validated: (options.validatedProviders ?? []).includes(p.provider_id) })),
    getObservabilityStatus: async () => mockObservabilityStatus(options.observabilityBackend ?? "elasticsearch"),
    createProject: async (name) => {
      requireWrite();
      return { id: nextId("proj"), name };
    },
    createEnvironment: async (input): Promise<Environment> => {
      requireWrite();
      const env = { ...input, id: nextId("env") };
      environments.push(env);
      return env;
    },
    validateBlueprint: async (input) => {
      requireWrite();
      const providerId = input.constraints?.provider_id;
      const provider = MOCK_PROVIDERS.find((p) => p.provider_id === providerId);
      const errors = provider
        ? input.components
            .filter((c) => !provider.capabilities.some((k) => k.component === c.type && k.modes.includes(c.mode)))
            .map((c) => ({
              component: c.type,
              provider_id: provider.provider_id,
              message: `${c.type} (${c.mode}) is not supported`,
            }))
        : [];
      return { valid: errors.length === 0, errors };
    },
    createBlueprintVersion: async (input): Promise<Blueprint> => {
      requireWrite();
      return { ...input, id: nextId("bp"), version: 1, status: "validated" };
    },
    planDeployment: async (blueprintId, blueprintVersion) => {
      requireWrite();
      const run: DeploymentRun & { polls: number; progress?: boolean } = {
        id: nextId("run"),
        action: "plan",
        status: "plan_queued",
        blueprint_id: blueprintId,
        blueprint_version: blueprintVersion,
        requested_by: `${role}@acme-demo.example`,
        polls: 0,
        progress: true,
      };
      runs.set(run.id, run);
      return { ...run };
    },
    getDeployment: async (id) => {
      requireSession();
      const run = runs.get(id);
      if (!run) throw new ApiError(404, "not_found");
      run.polls += 1;
      if (run.progress) {
        run.status = run.polls > 1 && run.status === "plan_queued" ? "planned" : run.status;
        if (run.status === "planned") Object.assign(run, { outputs: planOutputs(), policy_results: MOCK_POLICIES });
      }
      const { polls: _polls, progress: _progress, ...out } = run;
      return out;
    },
    getDeploymentLogs: async (id) => {
      requireSession();
      if (!runs.has(id)) throw new ApiError(404, "not_found");
      return ["Planning deployment...", "Rendering terraform plan...", "Plan completed successfully"].map(
        (message, i) => ({ seq: i + 1, ts: OBSERVED_AT, level: "info", message }),
      );
    },
    approveDeployment: async (id, comment): Promise<Approval> => {
      requireWrite("approve");
      const run = runs.get(id);
      if (!run) throw new ApiError(404, "not_found");
      if (options.separationOfDuties && run.requested_by === `${role}@acme-demo.example`)
        throw new ApiError(409, "separation_of_duties", "Separation of duties: the requester cannot approve their own run");
      run.status = "approved";
      return { id: nextId("appr"), run_id: id, type: "apply", decision: "approved", approver: `${role}@acme-demo.example`, comment };
    },
    rejectDeployment: async (id, comment): Promise<Approval> => {
      requireWrite("approve");
      const run = runs.get(id);
      if (!run) throw new ApiError(404, "not_found");
      run.status = "rejected";
      return { id: nextId("appr"), run_id: id, type: "apply", decision: "rejected", approver: `${role}@acme-demo.example`, comment };
    },
    listObservedResources: async () => {
      requireSession();
      return gateway(MOCK_RESOURCES);
    },
    listIncidents: async (state) => {
      requireSession();
      return MOCK_INCIDENTS.filter((i) => !state || i.state === state);
    },
    listEnvironments: async () => {
      requireSession();
      return [...environments];
    },
    listDeployments: async () => {
      requireSession();
      return [...runs.values()].map(({ polls: _p, progress: _g, ...r }) => r);
    },
    listAccounts: async () => {
      requireSession();
      return [...accounts];
    },
    verifyAccount: async (id) => {
      requireSession();
      const ok = accounts.find((a) => a.id === id)?.status === "verified";
      return { ok, checks: [{ name: "assume_role", ok, message: ok ? "Role assumed" : "Account not verified" }] };
    },
    putStateBackend: async (environmentId, input) => {
      requireWrite();
      return { ...input, id: `sb-${environmentId}`, status: "active", verified_at: OBSERVED_AT };
    },
    verifyStateBackend: async () => {
      requireSession();
      return {
        ok: true,
        checks: [
          { name: "access", ok: true },
          { name: "lock", ok: true },
          { name: "encryption", ok: true },
        ],
      };
    },
    listSecurityFindings: async () => {
      requireSession();
      return MOCK_FINDINGS;
    },
    getMetrics: async (resourceId, metric) => {
      requireSession();
      // res-s3 has no observation at all, so its series is missing.
      return gateway(resourceId === "res-s3" ? undefined : metricSeries(resourceId, metric));
    },
    getLogs: async (resourceId) => {
      requireSession();
      return gateway(resourceId === "res-s3" ? undefined : MOCK_LOGS);
    },
    getTraces: async (resourceId) => {
      requireSession();
      return gateway(resourceId === "res-s3" ? undefined : MOCK_TRACES);
    },
    getStreams: async () => {
      requireSession();
      return gateway(MOCK_STREAMS);
    },
    getQuality: async () => {
      requireSession();
      return gateway(MOCK_QUALITY);
    },
    getLineage: async () => {
      requireSession();
      return gateway(MOCK_LINEAGE);
    },
    registerResource: async (input) => {
      requireWrite();
      return { id: nextId("res"), name: input.resource_identifiers[0] ?? "registered", type: "compute" };
    },
    listDeliveryRuns: async () => {
      requireSession();
      return MOCK_DELIVERY_RUNS;
    },
    getDora: async () => {
      requireSession();
      return { status: "ok", deployment_frequency_per_day: 2.5, lead_time_seconds_median: 5400, change_failure_rate: 0.08, time_to_restore_seconds_median: 1800 };
    },
    listSlos: async () => {
      requireSession();
      return MOCK_SLOS;
    },
    listAnomalyJobs: async () => {
      requireSession();
      return MOCK_ANOMALIES;
    },
    getAlertZeroMetrics: async () => {
      requireSession();
      return { volume: 120, deduplication_ratio: 0.62, suppressed_count: 45, actionable_backlog: 3, observability_status: "ok" };
    },
    listOncallSchedules: async () => {
      requireSession();
      return MOCK_ONCALL;
    },
    listStandingApprovals: async () => {
      requireSession();
      return [...standing];
    },
    createStandingApproval: async (input) => {
      requireWrite("approve");
      const created: StandingApproval = { ...input, id: nextId("sa"), created_by: `${role}@acme-demo.example`, uses: 0 };
      standing.push(created);
      return created;
    },
    listHandovers: async () => {
      requireSession();
      return MOCK_HANDOVERS;
    },
    analyzeIncident: async (id) => {
      requireSession();
      if (!MOCK_INCIDENTS.some((i) => i.id === id)) throw new ApiError(404, "not_found");
      return {
        fallback: true,
        output: {
          summary: "Cluster status is red because a data node left the cluster.",
          evidence: [{ resource_id: "res-es", metric: "cluster_status", source: "dataobs", observed_at: OBSERVED_AT }],
        },
      };
    },
    proposeRemediations: async (id) => {
      requireSession();
      if (!MOCK_INCIDENTS.some((i) => i.id === id)) throw new ApiError(404, "not_found");
      return MOCK_REMEDIATIONS.filter((r) => r.incident_id === id);
    },
    createChangeRequest: async (input) => {
      requireWrite();
      const cr: ChangeRequest = { id: nextId("cr"), kind: "standard", state: "draft", ...input };
      changeRequests.push(cr);
      return cr;
    },
    listChangeRequests: async () => {
      requireSession();
      return changeRequests.map((c) => ({ ...c }));
    },
    getChangeRequest: async (id) => {
      requireSession();
      return { ...findCr(id) };
    },
    getEvidence: async (id) => {
      requireSession();
      const cr = findCr(id);
      return {
        checksum: cr.evidence_checksum ?? "sha256:none",
        content: { change_request_id: id, ...MOCK_EVIDENCE_CONTENT },
        notice: "Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.",
      };
    },
    buildImplementationPackage: async (id): Promise<ImplementationPackage> => {
      requireWrite("approve");
      const cr = findCr(id);
      return { id: `pkg-${id}`, change_request_id: id, version: 1, content: { steps: ["plan", "approve", "apply"] }, checksum: "sha256:77d0", ticket_ref: cr.ticket_ref };
    },
    getImplementationPackage: async (id): Promise<ImplementationPackage> => {
      requireSession();
      const cr = findCr(id);
      return { id: `pkg-${id}`, change_request_id: id, version: 1, content: { steps: ["plan", "approve", "apply"] }, checksum: "sha256:77d0", ticket_ref: cr.ticket_ref };
    },
    createChangeTicket: async (id, ticketRef) => {
      requireWrite("approve");
      const cr = findCr(id);
      cr.ticket_ref = ticketRef ?? "CHG0010099";
      cr.unmet_conditions = cr.unmet_conditions?.filter((c) => c !== "ticket");
      return { ...cr };
    },
    breakGlass: async (id, reason) => {
      requireWrite("approve");
      if (!reason.trim()) throw new ApiError(422, "reason_required", "A reason is required");
      const cr = findCr(id);
      Object.assign(cr, { kind: "break_glass", state: "approved", reason, unmet_conditions: [] });
      return { ...cr };
    },
    getGovernanceProfile: async (environmentId) => {
      requireSession();
      const p = profiles.get(environmentId);
      if (!p) throw new ApiError(404, "not_found");
      return { ...p };
    },
    putGovernanceProfile: async (environmentId, profile) => {
      requireWrite("admin");
      profiles.set(environmentId, profile);
      return { ...profile };
    },
    getPromotionPath: async (projectId) => {
      requireSession();
      const p = promotion.get(projectId);
      if (!p) throw new ApiError(404, "not_found");
      return { ordered_environment_ids: [...p.ordered_environment_ids] };
    },
    putPromotionPath: async (projectId, path) => {
      requireWrite("admin");
      promotion.set(projectId, path);
      return path;
    },
    listFreezes: async () => {
      requireSession();
      return [...freezes];
    },
    createFreeze: async (input) => {
      requireWrite("admin");
      freezes.push(input);
      return input;
    },
    listDriftFindings: async () => {
      requireSession();
      return MOCK_DRIFT;
    },
    listConnections: async () => {
      requireSession();
      return [...connections];
    },
    createConnection: async (input) => {
      requireWrite("admin");
      const c: Connection = { ...input, id: nextId("conn"), status: "unverified" };
      connections.push(c);
      return c;
    },
    verifyConnection: async (id) => {
      requireSession();
      const ok = connections.find((c) => c.id === id)?.status === "verified";
      return { ok, checks: [{ name: "secret_resolves", ok, message: ok ? "Reference resolves" : "Connection not verified" }] };
    },
    createAccount: async (input) => {
      requireWrite("admin");
      const a: Account = { ...input, id: nextId("acct"), status: "unverified" };
      accounts.push(a);
      return a;
    },
    listPolicies: async () => {
      requireSession();
      return MOCK_TENANT_POLICIES;
    },
    getUsage: async (): Promise<Usage> => {
      requireSession();
      return MOCK_USAGE;
    },
    listConnectors: async () => {
      requireSession();
      return MOCK_CONNECTORS;
    },
    listConnectorPlugins: async () => {
      requireSession();
      return [...plugins];
    },
    installConnectorPlugin: async (pkg, signature) => {
      requireWrite("admin");
      if (signature.size === 0) throw new ApiError(422, "plugin_rejected", "Signature is missing or invalid");
      const plugin: ConnectorPlugin = {
        id: nextId("plug"),
        platform_id: pkg.name.replace(/\.[^.]+$/, ""),
        version: "1.0.0",
        signature_valid: true,
        installed_at: OBSERVED_AT,
      };
      plugins.push(plugin);
      return plugin;
    },
    listAccessRequests: async () => {
      requireSession();
      return accessRequests.map((r) => ({ ...r }));
    },
    createAccessRequest: async (input) => {
      requireWrite("write");
      const r: AccessRequest = {
        ...input,
        id: nextId("ar"),
        requested_by: `${role}@acme-demo.example`,
        state: "pending_approval",
        policy_results: [{ rule_id: "connector.scope_allowed", severity: "blocking", passed: true }],
        plan_preview: mockPlanPreview(input.access_mode, input.scope),
        approvals: [],
      };
      accessRequests.push(r);
      return { ...r };
    },
    getAccessRequest: async (id) => {
      requireSession();
      return { ...findRequest(id) };
    },
    approveAccessRequest: async (id, comment) => {
      requireWrite("approve");
      const r = findRequest(id);
      if (r.state !== "pending_approval") throw new ApiError(409, "conflict", "Request is not waiting for approval");
      const hasTenant = (r.approvals ?? []).some((a) => a.kind === "tenant_approver");
      const kind = r.access_mode === "write" && hasTenant ? "data_owner" : "tenant_approver";
      r.approvals = [...(r.approvals ?? []), { approver: `${role}@acme-demo.example`, kind, decision: "approved", comment }];
      if (r.access_mode === "read" || kind === "data_owner") {
        r.state = "active";
        r.decided_at = OBSERVED_AT;
        accessGrants.push({
          id: nextId("gr"),
          request_id: r.id,
          platform_id: r.platform_id,
          state: "active",
          granted_mode: r.access_mode,
          granted_scope: r.scope,
          expires_at: "2026-04-15T10:00:00Z",
          next_review_at: "2026-03-15T10:00:00Z",
        });
      }
      return { ...r };
    },
    rejectAccessRequest: async (id, comment) => {
      requireWrite("approve");
      const r = findRequest(id);
      if (r.state !== "pending_approval") throw new ApiError(409, "conflict", "Request is not waiting for approval");
      r.approvals = [...(r.approvals ?? []), { approver: `${role}@acme-demo.example`, kind: "tenant_approver", decision: "rejected", comment }];
      r.state = "rejected";
      r.decided_at = OBSERVED_AT;
      return { ...r };
    },
    revokeAccessRequest: async (id) => {
      requireWrite("approve");
      const r = findRequest(id);
      if (r.state !== "active" && r.state !== "review_due") throw new ApiError(409, "conflict", "Only an active grant can be revoked");
      r.state = "revoked";
      accessGrants.filter((g) => g.request_id === id).forEach((g) => (g.state = "revoked"));
      return { ...r };
    },
    listAccessGrants: async () => {
      requireSession();
      return accessGrants.map((g) => ({ ...g }));
    },
    listAuditEvents: async (resourceType) => {
      requireSession();
      const events: AuditEvent[] = [
        { id: "au-1", seq: 1, tenant_id: MOCK_TENANT, actor_type: "user", actor_id: "admin@acme-demo.example", action: "environment.create", resource_type: "environment", resource_id: "env-dev", ts: OBSERVED_AT, hash: "h1a2b3" },
        { id: "au-2", seq: 2, tenant_id: MOCK_TENANT, actor_type: "user", actor_id: "approver@acme-demo.example", action: "deployment.approve", resource_type: "deployment", resource_id: "run-seed", ts: OBSERVED_AT, prev_hash: "h1a2b3", hash: "h4d5e6" },
      ];
      return events.filter((e) => !resourceType || e.resource_type === resourceType);
    },
  };
}

/** Default instance for VITE_DPE_USE_MOCK=true. Starts signed out. */
export const mockClient: DpeClient = createMockClient();
