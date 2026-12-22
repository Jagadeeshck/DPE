import { ApiError } from "./client";
import type { DpeClient } from "./client";
import type {
  Approval,
  Blueprint,
  DeploymentRun,
  Environment,
  Incident,
  Me,
  ObservedResource,
  Permission,
  ProviderInfo,
  Role,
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
  { id: "res-kafka", name: "orders-stream", type: "streaming", health: { state: "healthy", evidence: ev("dataobs", "broker_up") } },
  { id: "res-pg", name: "billing-db", type: "rdbms", health: { state: "degraded", evidence: ev("dataobs", "replica_lag_seconds") } },
  { id: "res-es", name: "search-prod", type: "search", health: { state: "unhealthy", evidence: ev("dataobs", "cluster_status") } },
  { id: "res-s3", name: "lake-raw", type: "object_storage" },
];

const MOCK_INCIDENTS: Incident[] = [
  { id: "inc-1", severity: "high", title: "search-prod cluster red", state: "open", opened_at: OBSERVED_AT, resource_id: "res-es" },
];

export interface MockOptions {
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
  const runs = new Map<string, DeploymentRun & { polls: number }>();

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
      };
    },
    listProviders: async () => MOCK_PROVIDERS,
    createProject: async (name) => {
      requireWrite();
      return { id: nextId("proj"), name };
    },
    createEnvironment: async (input): Promise<Environment> => {
      requireWrite();
      return { ...input, id: nextId("env") };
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
      const run: DeploymentRun & { polls: number } = {
        id: nextId("run"),
        action: "plan",
        status: "plan_queued",
        blueprint_id: blueprintId,
        blueprint_version: blueprintVersion,
        polls: 0,
      };
      runs.set(run.id, run);
      return { ...run };
    },
    getDeployment: async (id) => {
      requireSession();
      const run = runs.get(id);
      if (!run) throw new ApiError(404, "not_found");
      run.polls += 1;
      run.status = run.polls > 1 ? "planned" : "plan_queued";
      return { ...run };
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
      return { id: nextId("appr"), run_id: id, type: "apply", decision: "approved", approver: `${role}@acme-demo.example`, comment };
    },
    rejectDeployment: async (id, comment): Promise<Approval> => {
      requireWrite("approve");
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
  };
}

/** Default instance for VITE_DPE_USE_MOCK=true. Starts signed out. */
export const mockClient: DpeClient = createMockClient();
