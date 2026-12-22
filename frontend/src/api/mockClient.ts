import { ApiError } from "./client";
import type { DpeClient } from "./client";
import type {
  Account,
  Approval,
  Blueprint,
  DeploymentRun,
  Environment,
  Incident,
  Me,
  PolicyResult,
  ObservedResource,
  Permission,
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
    capabilities: [
      { component: "streaming", modes: ["managed"] },
      { component: "rdbms", modes: ["managed"] },
      { component: "object_storage", modes: ["managed"] },
      { component: "compute", modes: ["managed"] },
    ],
  },
];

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
export interface MockOptions {
  /** When true, approving a run requested by the same user fails with 409 separation_of_duties. */
  separationOfDuties?: boolean
  role?: Role;
  tenantStatus?: TenantStatus;
  /** When true the client starts with a session. Default false (signed out). */
  signedIn?: boolean;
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

  const requireSession = () => {
    if (!signedIn) throw new ApiError(401, "unauthorized");
  };
  const requireWrite = (permission: Permission = "write") => {
    requireSession();
    if (tenantStatus === "suspended") throw new ApiError(403, "tenant_suspended", "Tenant is suspended");
    if (!PERMISSIONS[role].includes(permission)) throw new ApiError(403, "forbidden", "Role lacks permission");
  };

  return {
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
        refresh_interval: 15,
      };
    },
    listProviders: async () => MOCK_PROVIDERS,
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
      return { observability_status: "ok", data: MOCK_RESOURCES };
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
      return MOCK_ACCOUNTS;
    },
    verifyAccount: async (id) => {
      requireSession();
      const ok = MOCK_ACCOUNTS.find((a) => a.id === id)?.status === "verified";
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
  };
}

/** Default instance for VITE_DPE_USE_MOCK=true. Starts signed out. */
export const mockClient: DpeClient = createMockClient();
