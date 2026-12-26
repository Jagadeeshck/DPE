import type { components } from "./generated/schema";
export type EnvType = "dev" | "test" | "prod";
export type CloudProvider = "aws" | "gcp" | "azure";
export interface BuilderState {
  projectName: string;
  environmentName: string;
  environmentType: EnvType;
  cloudProvider: CloudProvider;
  components: {
    kafka: boolean;
    rdbms: boolean;
    elasticsearch: boolean;
    objectStorage: boolean;
    spark: boolean;
    observability: boolean;
  };
  requirements: {
    dataVolumeGbPerDay: number;
    retentionDays: number;
    availabilityTarget: string;
    budgetPreference: "low" | "balanced" | "performance";
    complianceRequirements: string;
    notes: string;
  };
}

/* Types below follow docs/contracts/rest-api-v1.yaml components/schemas. */
export type Role = "viewer" | "builder" | "approver" | "admin";
export type Permission = "read" | "write" | "approve" | "admin";
export type TenantStatus = "active" | "suspended";

export interface SecretRef {
  backend: "aws_secrets_manager" | "gcp_secret_manager" | "azure_key_vault" | "env";
  name: string;
  scope: string;
}

export interface Membership {
  tenant_id: string;
  name: string;
  role: Role;
  tenant_status: TenantStatus;
  oidc_issuer: string | null;
  oidc_client_id: string | null;
}

export interface Me {
  tenant_id: string;
  user_id: string;
  role: Role;
  tenant_status: TenantStatus;
  permissions: Permission[];
  /** Tenants of the caller, active tenant first. Absent from older servers. */
  memberships?: Membership[];
  /** Tenant setting `refresh_interval` in seconds. Absent means the console default (15). */
  refresh_interval?: number;
  /** Assumption: tenant setting `observability_mode` is echoed by GET /v1/me. Absent means not reported. */
  observability_mode?: "shared" | "dedicated";
}

export interface ApiErrorBody {
  code: string;
  message?: string;
  details?: Array<Record<string, unknown>>;
}

export type ComponentType =
  | "streaming"
  | "rdbms"
  | "search"
  | "object_storage"
  | "compute"
  | "observability";

export interface ProviderInfo {
  provider_id: string;
  contract_version: string;
  capabilities: Array<{ component: ComponentType; modes: string[] }>;
  /** False until the provider is validated on a real account. The console shows "Preview" only for an explicit false. */
  validated?: boolean;
}

/** GET /v1/observability/status, generated from docs/contracts/rest-api-v1.yaml. */
export type ObservabilityStatus = components["schemas"]["ObservabilityStatus"];

export interface Named {
  id: string;
  name: string;
  parent_id?: string;
}

export interface EnvironmentCreate {
  name: string;
  project_id: string;
  provider_id: string;
  region: string;
  policy_profile?: string;
  account_id?: string;
  production?: boolean;
}
export type Environment = EnvironmentCreate & { id: string };

export interface ComponentSpec {
  type: ComponentType;
  mode: string;
  settings?: Record<string, unknown>;
}
export interface BlueprintInput {
  project_id: string;
  environment_id: string;
  components: ComponentSpec[];
  constraints?: Record<string, unknown>;
}
export type Blueprint = BlueprintInput & { id: string; version: number; status?: "draft" | "validated" };

export interface ValidationResult {
  valid: boolean;
  errors: Array<{ component?: string; provider_id?: string; message?: string }>;
}

export interface PolicyResult {
  rule_id: string;
  severity: string;
  passed: boolean;
  message?: string;
  remediation?: string;
}

export type RunStatus =
  | "draft" | "validated" | "plan_queued" | "planned" | "policy_checked" | "approved" | "rejected"
  | "apply_queued" | "applied" | "failed" | "cancelled" | "interrupted" | "needs_review";

export interface DeploymentRun {
  id: string;
  action: "plan" | "apply" | "destroy";
  status: RunStatus;
  blueprint_id?: string;
  blueprint_version: number;
  plan_run_id?: string;
  attempts?: number;
  requested_by?: string;
  outputs?: Record<string, unknown>;
  policy_results?: PolicyResult[];
}

/** Plan summary and cost estimate travel in `DeploymentRun.outputs` (`plan_summary`, `cost_estimate`). */
export interface PlanSummary {
  add: number;
  change: number;
  destroy: number;
}
export interface CostEstimate {
  monthly: number;
  currency: string;
}
export interface SecurityFinding {
  id: string;
  severity: string;
  title: string;
  resource_id?: string;
}
export interface Account {
  id: string;
  provider_id: string;
  external_id: string;
  connection_id: string;
  status: string;
  verified_at?: string;
}
export interface Check {
  ok: boolean;
  checks?: Array<{ name?: string; ok?: boolean; message?: string }>;
}
export interface StateBackendInput {
  strategy: "tenant_account" | "tfc_workspace" | "platform_managed";
  account_id: string;
  /** Non-secret settings only. Credentials are referenced through SecretRef. */
  config?: Record<string, unknown>;
}
export interface StateBackend extends StateBackendInput {
  id: string;
  status: "pending" | "active" | "failed";
  verified_at?: string;
}
export interface RunLog {
  seq: number;
  ts: string;
  level: string;
  message: string;
}

export interface Approval {
  id: string;
  run_id: string;
  type: "apply" | "destroy";
  decision: "approved" | "rejected";
  approver: string;
  comment?: string;
  decided_at?: string;
}

export interface ChangeWindow {
  start: string;
  end: string;
  recurrence?: string | null;
}
export interface GovernanceProfile {
  required_approvals: number;
  allowed_windows?: ChangeWindow[];
  freeze_active?: boolean;
  require_ticket?: boolean;
  ticket_system?: "servicenow" | "jira" | null;
  allow_standing_approvals?: boolean;
  drift_schedule?: string | null;
  require_predecessor_applied?: boolean;
  allow_external_write?: boolean;
}
export interface Freeze {
  environment_ids: string[];
  start: string;
  end: string;
  reason?: string;
}
export interface ChangeRequest {
  id: string;
  environment_id: string;
  kind: "standard" | "break_glass";
  state: string;
  blueprint_version?: number;
  plan_run_id?: string;
  ticket_ref?: string;
  reason?: string;
  unmet_conditions?: Array<"predecessor" | "approvals" | "window" | "freeze" | "ticket" | "policy">;
  evidence_ref?: string;
  evidence_checksum?: string;
}
export interface EvidenceBundle {
  checksum: string;
  content: Record<string, unknown>;
  notice?: string;
}

export interface ConnectorInfo {
  platform_id: string;
  contract_version: string;
  capabilities: { access_modes?: Array<"read" | "write">; scope_types?: string[]; auth_methods?: string[] };
  data_owner?: string | null;
}
export interface ConnectorPlugin {
  id: string;
  platform_id: string;
  version: string;
  manifest?: Record<string, unknown>;
  signature_valid: boolean;
  installed_at?: string;
}
export interface AccessRequestInput {
  platform_id: string;
  access_mode: "read" | "write";
  scope: Record<string, unknown>;
  justification: string;
  duration: string;
}
export type AccessRequest = AccessRequestInput & {
  id: string;
  requested_by: string;
  state:
    | "submitted" | "policy_checked" | "pending_approval" | "approved" | "rejected" | "granting"
    | "active" | "review_due" | "expired" | "revoked" | "failed";
  policy_results?: PolicyResult[];
  plan_preview?: string[] | null;
  approvals?: Array<{ approver?: string; kind?: "tenant_approver" | "data_owner"; decision?: string; comment?: string }>;
  decided_at?: string;
};
export interface AccessGrant {
  id: string;
  request_id: string;
  platform_id: string;
  state: string;
  granted_mode?: "read" | "write";
  granted_scope?: Record<string, unknown>;
  expires_at?: string;
  next_review_at?: string | null;
  resource_id?: string | null;
}

export type HealthState = "healthy" | "degraded" | "unhealthy" | "unknown";
export interface Evidence {
  source: string;
  observed_at: string;
  metric: string;
  value?: unknown;
}
export interface HealthStatus {
  state: HealthState;
  evidence: Evidence[];
}
export interface GatewayResult<T = unknown> {
  observability_status: "ok" | "degraded" | "unsupported_version";
  data?: T;
}
/** Item of GET /v1/observability/resources `data`. `health` is absent when nothing was observed. */
export interface ObservedResource {
  id: string;
  name: string;
  type: ComponentType;
  environment_id?: string;
  health?: HealthStatus;
}

export interface Incident {
  id: string;
  severity: string;
  title: string;
  state: "open" | "acknowledged" | "cleared" | "resolved";
  opened_at: string;
  resource_id?: string;
  cleared_at?: string;
  alert_count?: number;
  source_ref?: string;
}
export interface RemediationAction {
  id: string;
  incident_id: string;
  summary: string;
  blueprint_diff: Record<string, unknown>;
  impact: string;
  risk: "low" | "medium" | "high";
}
export interface Slo {
  id?: string;
  resource_id: string;
  target: number;
  window: string;
  indicator: string;
  attainment?: number;
  error_budget_remaining?: number;
  burn_rate?: number;
}
export interface AlertZeroMetrics {
  volume?: number;
  deduplication_ratio?: number;
  suppressed_count?: number;
  actionable_backlog?: number;
  observability_status?: string;
}
export interface OncallSchedule {
  id?: string;
  rotation: Array<Record<string, unknown>>;
  escalation: string[];
  business_hours?: Record<string, unknown>;
}
export interface StandingApproval {
  id: string;
  created_by: string;
  scope: { environment_ids?: string[]; resource_types?: string[]; runbook_ids?: string[] };
  risk_ceiling?: "low";
  expires_at: string;
  max_uses: number;
  uses?: number;
}
export interface HandoverReport {
  id: string;
  period_start: string;
  period_end: string;
  content: {
    incidents_handled?: string[];
    actions_taken?: string[];
    open_incidents?: string[];
    pending_decisions?: string[];
    notice?: string;
  };
}
export interface Dora {
  status: "ok" | "no_data";
  deployment_frequency_per_day?: number;
  lead_time_seconds_median?: number;
  change_failure_rate?: number;
  time_to_restore_seconds_median?: number;
}
export interface AuditEvent {
  id: string;
  seq: number;
  tenant_id: string;
  actor_type: "user" | "agent" | "system";
  actor_id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  ts: string;
  metadata?: Record<string, unknown>;
  prev_hash?: string;
  hash: string;
}
export interface Usage {
  records?: Array<{ kind?: string; quantity?: number; resource_id?: string; ts?: string }>;
  quotas?: Array<{ name?: string; limit?: number; used?: number }>;
}

/** Query window for observability reads. Both values are ISO 8601. */
export interface TimeRange {
  from: string;
  to: string;
}
/** Frontend shapes for GET /v1/observability/* `data` (the contract leaves the payload untyped). */
export interface MetricSeries {
  metric: string;
  unit?: string;
  source: string;
  observed_at: string;
  points: Array<{ ts: string; value: number }>;
}
export interface LogEntry {
  ts: string;
  level: string;
  message: string;
}
export interface TraceSummary {
  trace_id: string;
  name: string;
  duration_ms: number;
  status: string;
  ts: string;
}
export interface StreamStat {
  resource_id: string;
  stream: string;
  lag?: number;
  throughput_per_s?: number;
  source: string;
  observed_at: string;
}
export interface QualityResult {
  id: string;
  resource_id: string;
  rule: string;
  status: "pass" | "fail";
  source: string;
  observed_at: string;
}
export interface LineageGraph {
  nodes: Array<{ id: string; label: string; type?: string }>;
  edges: Array<{ from: string; to: string }>;
}
export interface RegisterResourceInput {
  provider_id: CloudProvider;
  account_id: string;
  resource_identifiers: string[];
  secret_ref: SecretRef;
}
/** Item of GET /v1/delivery/runs (contract: free-form objects). */
export interface DeliveryRun {
  id: string;
  pipeline: string;
  status: string;
  started_at: string;
  error?: string;
}
/** Item of GET /v1/anomaly-jobs (contract: free-form objects). */
export interface AnomalyJob {
  id: string;
  name: string;
  resource_id?: string;
  state: string;
}
export interface StandingApprovalInput {
  scope: StandingApproval["scope"];
  risk_ceiling?: "low";
  expires_at: string;
  max_uses: number;
}
export interface ChangeRequestInput {
  environment_id: string;
  blueprint_version: number;
  plan_run_id: string;
  ticket_ref?: string;
}
export interface AgentResult {
  output: Record<string, unknown>;
  fallback: boolean;
}

export interface ConnectionInput {
  provider_id: string;
  secret_ref: SecretRef;
  metadata?: Record<string, unknown>;
}
export type Connection = ConnectionInput & { id: string; status: string; verified_at?: string };
export interface AccountInput {
  provider_id: string;
  external_id: string;
  connection_id: string;
}
export interface Policy {
  id: string;
  scope?: "default" | "tenant";
  severity: "info" | "warning" | "blocking";
  non_overridable?: boolean;
  rule: Record<string, unknown>;
}
export interface PromotionPath {
  ordered_environment_ids: string[];
}
export interface ImplementationPackage {
  id: string;
  change_request_id: string;
  version: number;
  content: Record<string, unknown>;
  checksum: string;
  ticket_ref?: string;
}
/** Assumption: GET /v1/drift/findings. Drift detection only reports, it never applies. */
export interface DriftFinding {
  id: string;
  environment_id: string;
  resource: string;
  summary: string;
  detected_at: string;
}

/* Authentication realms. Shapes follow the /v1/auth router (docs/contracts/rest-api-v1.yaml is bumped by FEAT-004). */
export type RealmType = "native" | "oidc" | "jwt";
export type NativeLoginMode = "enabled" | "break_glass_only" | "disabled";
export interface AuthDiscovery {
  native_login: NativeLoginMode;
  realms: Array<{ name: string; type: RealmType }>;
}
export interface LoginRequest {
  username: string;
  password: string;
  /** Tenant slug or an email domain. Optional when the username is an email. */
  tenant?: string;
  new_password?: string;
}
export interface TokenBody {
  step: "complete";
  access_token: string;
  token_type: string;
  expires_in: number;
  refresh_token: string;
  /** Shown once, only when MFA enrolment just finished. */
  recovery_codes?: string[];
}
export type LoginResult =
  | { step: "password_change_required" }
  | { step: "mfa_enrol" | "mfa_required"; mfa_token: string }
  | TokenBody;
export interface MfaEnrolment {
  secret: string;
  otpauth_uri: string;
  step: "mfa_verify";
}
export interface MfaStatus {
  enrolled: boolean;
  pending: boolean;
  required_by_policy: boolean;
}
export interface MfaVerifyInput {
  mfa_token?: string;
  code?: string;
  recovery_code?: string;
}
export type MfaVerifyResult = TokenBody | { step: "enrolled"; recovery_codes: string[] };
export interface AuthRealm {
  id: string;
  name: string;
  type: RealmType;
  order: number;
  enabled: boolean;
  config: Record<string, unknown>;
  /** The built-in dpe-native realm. It cannot be changed or deleted. */
  internal: boolean;
  created_at: string;
  updated_at: string;
}
export interface AuthRealmInput {
  name: string;
  type: RealmType;
  enabled?: boolean;
  config: Record<string, unknown>;
}
export interface AuthRealmUpdate {
  name?: string;
  enabled?: boolean;
  config?: Record<string, unknown>;
}
export interface RealmTestResult {
  ok: boolean;
  checks: Array<{ name: string; ok: boolean; keys?: unknown[] }>;
}
/** A role-mapping rule: exactly one key. */
export type MappingRule =
  | { all: MappingRule[] }
  | { any: MappingRule[] }
  | { except: MappingRule }
  | { field: { name: string; equals?: string; in?: string[]; any_of?: string[]; glob?: string } };
export interface RoleMapping {
  id: string;
  name: string;
  enabled: boolean;
  roles: Role[];
  rules: MappingRule | Record<string, never>;
  created_at: string;
  updated_at: string;
}
export interface RoleMappingInput {
  name: string;
  roles: Role[];
  rules: MappingRule;
  enabled?: boolean;
}
export interface MappingPreviewInput {
  realm: string;
  username: string;
  email: string;
  claims: Record<string, unknown>;
}
export interface MappingPreview {
  role: Role | null;
  matched: string[];
}
export interface LocalUser {
  id: string;
  username: string;
  email: string;
  status: "active" | "disabled";
  role: Role | null;
  mfa_enrolled: boolean;
  must_change_password: boolean;
  locked: boolean;
  last_login_at: string | null;
  created_at: string;
}
export interface LocalUserInput {
  username: string;
  email: string;
  role?: Role;
}
export interface LocalUserUpdate {
  status?: "active" | "disabled";
  role?: Role;
  reset_password?: boolean;
}
/** `one_time_password` is returned once, on create without a password or on a reset. */
export type LocalUserWithSecret = LocalUser & { one_time_password?: string };
