import { createContext, createElement, useContext } from "react";
import type { ReactNode } from "react";
import type {
  AccessGrant,
  AuthDiscovery,
  AuthRealm,
  AuthRealmInput,
  AuthRealmUpdate,
  LocalUser,
  LocalUserInput,
  LocalUserUpdate,
  LocalUserWithSecret,
  LoginRequest,
  LoginResult,
  MappingPreview,
  MappingPreviewInput,
  MfaEnrolment,
  MfaStatus,
  MfaVerifyInput,
  MfaVerifyResult,
  RealmTestResult,
  RoleMapping,
  RoleMappingInput,
  TokenBody,
  AccessRequest,
  AccessRequestInput,
  ConnectorInfo,
  ConnectorPlugin,
  Account,
  AccountInput,
  Connection,
  ConnectionInput,
  AuditEvent,
  DriftFinding,
  EvidenceBundle,
  Freeze,
  GovernanceProfile,
  ImplementationPackage,
  Policy,
  PromotionPath,
  Usage,
  AgentResult,
  AlertZeroMetrics,
  AnomalyJob,
  ChangeRequest,
  ChangeRequestInput,
  DeliveryRun,
  Dora,
  HandoverReport,
  LineageGraph,
  LogEntry,
  MetricSeries,
  OncallSchedule,
  QualityResult,
  RegisterResourceInput,
  RemediationAction,
  Slo,
  StandingApproval,
  StandingApprovalInput,
  StreamStat,
  TimeRange,
  TraceSummary,
  Approval,
  Blueprint,
  BlueprintInput,
  Check,
  DeploymentRun,
  Environment,
  EnvironmentCreate,
  GatewayResult,
  Incident,
  Me,
  Named,
  ObservedResource,
  ObservabilityStatus,
  ProviderInfo,
  RunLog,
  SecurityFinding,
  StateBackend,
  StateBackendInput,
  ValidationResult,
} from "./types";

/** Error parsed from the contract `Error` body. `status` is the HTTP status. */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  constructor(status: number, code: string, message?: string) {
    super(message ?? code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

/**
 * One method per operationId in docs/contracts/rest-api-v1.yaml that the screens use.
 * The tenant comes from the credential. No method takes or sends a tenant id.
 * Later features add methods here and in mockClient.ts.
 */
export interface DpeClient {
  /** Holds the bearer token in memory only. */
  setToken(token: string | null): void;
  getMe(): Promise<Me>;
  listProviders(): Promise<ProviderInfo[]>;
  /** GET /v1/observability/status. Not in the contract yet, so this is a frontend assumption. */
  getObservabilityStatus(): Promise<ObservabilityStatus>;
  createProject(name: string): Promise<Named>;
  createEnvironment(input: EnvironmentCreate): Promise<Environment>;
  validateBlueprint(input: BlueprintInput): Promise<ValidationResult>;
  createBlueprintVersion(input: BlueprintInput): Promise<Blueprint>;
  planDeployment(blueprintId: string, blueprintVersion: number): Promise<DeploymentRun>;
  getDeployment(id: string): Promise<DeploymentRun>;
  getDeploymentLogs(id: string, afterSeq?: number): Promise<RunLog[]>;
  approveDeployment(id: string, comment?: string): Promise<Approval>;
  rejectDeployment(id: string, comment?: string): Promise<Approval>;
  listObservedResources(environmentId?: string): Promise<GatewayResult<ObservedResource[]>>;
  listIncidents(state?: Incident["state"]): Promise<Incident[]>;
  listEnvironments(): Promise<Environment[]>;
  /** GET /v1/deployments (run list). */
  listDeployments(): Promise<DeploymentRun[]>;
  /** GET /v1/accounts. The contract only has POST today, so the list is a frontend assumption. */
  listAccounts(): Promise<Account[]>;
  verifyAccount(id: string): Promise<Check>;
  putStateBackend(environmentId: string, input: StateBackendInput): Promise<StateBackend>;
  verifyStateBackend(id: string): Promise<Check>;
  listSecurityFindings(): Promise<SecurityFinding[]>;
  getMetrics(resourceId: string, metric: string, range: TimeRange): Promise<GatewayResult<MetricSeries>>;
  getLogs(resourceId: string, range: TimeRange): Promise<GatewayResult<LogEntry[]>>;
  getTraces(resourceId: string | undefined, range: TimeRange): Promise<GatewayResult<TraceSummary[]>>;
  getStreams(range: TimeRange): Promise<GatewayResult<StreamStat[]>>;
  getQuality(range: TimeRange): Promise<GatewayResult<QualityResult[]>>;
  getLineage(): Promise<GatewayResult<LineageGraph>>;
  /** Assumption: POST /v1/observability/resources registers existing infrastructure by SecretRef. */
  registerResource(input: RegisterResourceInput): Promise<ObservedResource>;
  listDeliveryRuns(): Promise<DeliveryRun[]>;
  getDora(range: TimeRange): Promise<Dora>;
  listSlos(): Promise<Slo[]>;
  listAnomalyJobs(): Promise<AnomalyJob[]>;
  getAlertZeroMetrics(range: TimeRange): Promise<AlertZeroMetrics>;
  /** Assumption: the contract only has PUT /v1/oncall/schedules, the list is a GET on the same path. */
  listOncallSchedules(): Promise<OncallSchedule[]>;
  /** Assumption: the contract only has POST /v1/standing-approvals, the list is a GET on the same path. */
  listStandingApprovals(): Promise<StandingApproval[]>;
  createStandingApproval(input: StandingApprovalInput): Promise<StandingApproval>;
  listHandovers(): Promise<HandoverReport[]>;
  analyzeIncident(id: string): Promise<AgentResult>;
  proposeRemediations(id: string): Promise<RemediationAction[]>;
  createChangeRequest(input: ChangeRequestInput): Promise<ChangeRequest>;
  /** Assumption: GET /v1/change-requests lists the tenant's change requests. */
  listChangeRequests(): Promise<ChangeRequest[]>;
  getChangeRequest(id: string): Promise<ChangeRequest>;
  getEvidence(id: string): Promise<EvidenceBundle>;
  buildImplementationPackage(id: string): Promise<ImplementationPackage>;
  getImplementationPackage(id: string): Promise<ImplementationPackage>;
  createChangeTicket(id: string, ticketRef?: string): Promise<ChangeRequest>;
  breakGlass(id: string, reason: string): Promise<ChangeRequest>;
  getGovernanceProfile(environmentId: string): Promise<GovernanceProfile>;
  putGovernanceProfile(environmentId: string, profile: GovernanceProfile): Promise<GovernanceProfile>;
  getPromotionPath(projectId: string): Promise<PromotionPath>;
  putPromotionPath(projectId: string, path: PromotionPath): Promise<PromotionPath>;
  /** Assumption: GET /v1/freezes lists freezes. The contract only has POST. */
  listFreezes(): Promise<Freeze[]>;
  createFreeze(input: Freeze): Promise<Freeze>;
  /** Assumption: GET /v1/drift/findings. */
  listDriftFindings(): Promise<DriftFinding[]>;
  /** Assumption: GET /v1/connections lists connections. The contract only has POST. */
  listConnections(): Promise<Connection[]>;
  createConnection(input: ConnectionInput): Promise<Connection>;
  verifyConnection(id: string): Promise<Check>;
  createAccount(input: AccountInput): Promise<Account>;
  listPolicies(): Promise<Policy[]>;
  getUsage(): Promise<Usage>;
  listAuditEvents(resourceType?: string): Promise<AuditEvent[]>;
  listConnectors(): Promise<ConnectorInfo[]>;
  /** Assumption: GET /v1/connector-plugins lists installed plugins. The contract only has POST. */
  listConnectorPlugins(): Promise<ConnectorPlugin[]>;
  /** POST /v1/connector-plugins (multipart). The API rejects an invalid signature with 422 plugin_rejected. */
  installConnectorPlugin(pkg: File, signature: File): Promise<ConnectorPlugin>;
  listAccessRequests(): Promise<AccessRequest[]>;
  createAccessRequest(input: AccessRequestInput): Promise<AccessRequest>;
  getAccessRequest(id: string): Promise<AccessRequest>;
  approveAccessRequest(id: string, comment?: string): Promise<AccessRequest>;
  rejectAccessRequest(id: string, comment?: string): Promise<AccessRequest>;
  revokeAccessRequest(id: string): Promise<AccessRequest>;
  listAccessGrants(): Promise<AccessGrant[]>;
  /* Authentication realms (/v1/auth). Sign-in calls need no session; the rest need an admin session. */
  authDiscover(input: { email?: string; tenant?: string }): Promise<AuthDiscovery>;
  authLogin(input: LoginRequest): Promise<LoginResult>;
  authRefresh(refreshToken: string): Promise<TokenBody>;
  authLogout(refreshToken: string): Promise<void>;
  /** Without an mfaToken the call uses the current session (self-service enrolment). */
  mfaEnroll(mfaToken?: string): Promise<MfaEnrolment>;
  mfaVerify(input: MfaVerifyInput): Promise<MfaVerifyResult>;
  /** The caller's own MFA state (profile page). */
  mfaStatus(): Promise<MfaStatus>;
  /** Removes the caller's own TOTP after one valid code or recovery code. */
  mfaDisable(input: { code?: string; recovery_code?: string }): Promise<void>;
  listRealms(): Promise<AuthRealm[]>;
  createRealm(input: AuthRealmInput): Promise<AuthRealm>;
  updateRealm(id: string, input: AuthRealmUpdate): Promise<AuthRealm>;
  deleteRealm(id: string): Promise<void>;
  testRealm(id: string, token?: string): Promise<RealmTestResult>;
  orderRealms(ids: string[]): Promise<AuthRealm[]>;
  listRoleMappings(): Promise<RoleMapping[]>;
  createRoleMapping(input: RoleMappingInput): Promise<RoleMapping>;
  updateRoleMapping(id: string, input: Partial<RoleMappingInput>): Promise<RoleMapping>;
  deleteRoleMapping(id: string): Promise<void>;
  previewRoleMappings(input: MappingPreviewInput): Promise<MappingPreview>;
  listLocalUsers(): Promise<LocalUser[]>;
  createLocalUser(input: LocalUserInput): Promise<LocalUserWithSecret>;
  updateLocalUser(id: string, input: LocalUserUpdate): Promise<LocalUserWithSecret>;
  deleteLocalUser(id: string): Promise<void>;
  unlockLocalUser(id: string): Promise<LocalUser>;
}

const ClientContext = createContext<DpeClient | null>(null);

export function ApiProvider({ client, children }: { client: DpeClient; children: ReactNode }) {
  return createElement(ClientContext.Provider, { value: client }, children);
}

export function useClient(): DpeClient {
  const c = useContext(ClientContext);
  if (!c) throw new Error("useClient must be used inside ApiProvider");
  return c;
}
