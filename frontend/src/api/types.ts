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

export interface ValidationResponse {
  valid: boolean;
  errors: Array<{ field: string; message: string }>;
}
export interface DeploymentResponse {
  id: string;
  status: string;
}
