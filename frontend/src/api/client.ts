import { createContext, createElement, useContext } from "react";
import type { ReactNode } from "react";
import type {
  Account,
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
