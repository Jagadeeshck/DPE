import type { BuilderState } from "../api/types";

export const initialBuilderState: BuilderState = {
  projectName: "demo-project",
  environmentName: "dev-env",
  environmentType: "dev",
  cloudProvider: "aws",
  components: {
    kafka: true,
    rdbms: true,
    elasticsearch: true,
    objectStorage: true,
    spark: false,
    observability: true,
  },
  requirements: {
    dataVolumeGbPerDay: 100,
    retentionDays: 30,
    availabilityTarget: "99.9%",
    budgetPreference: "balanced",
    complianceRequirements: "",
    notes: "",
  },
};

export function buildConfig(state: BuilderState) {
  const base = {
    cloud_provider: state.cloudProvider,
    environment_type: state.environmentType,
    data_platforms: {
      kafka: state.components.kafka,
      rdbms: state.components.rdbms,
      elasticsearch: state.components.elasticsearch,
      object_storage: state.components.objectStorage,
      spark: state.components.spark,
    },
    configuration_management: "scripts",
    observability: {
      backend: state.components.observability ? "grafana" : "none",
    },
  } as Record<string, unknown>;

  if (state.cloudProvider === "aws")
    base.aws = {
      region: "us-east-1",
      vpc_id: "vpc-placeholder",
      kafka_cluster_name: "dpe-kafka",
      kafka_subnets: ["subnet-placeholder-a", "subnet-placeholder-b"],
      rdbms_identifier: "dpe-db",
      rdbms_username: "admin",
      rdbms_password: { value_from_env: "DPE_RDBMS_PASSWORD" },
      rdbms_subnet_group: "dpe-db-subnet-group",
      rdbms_security_groups: ["sg-placeholder"],
      elasticsearch_domain_name: "dpe-search",
      bucket_name: "dpe-bucket",
      emr_name: "dpe-emr",
      emr_service_role: "EMR_DefaultRole",
      emr_job_flow_role: "EMR_EC2_DefaultRole",
    };
  if (state.cloudProvider === "gcp")
    base.gcp = {
      project_id: "gcp-project-placeholder",
      region: "us-central1",
      vpc_network: "vpc-placeholder",
      rdbms_instance_name: "dpe-sql",
      rdbms_username: "admin",
      rdbms_password: { value_from_env: "DPE_RDBMS_PASSWORD" },
      bucket_name: "dpe-bucket",
      kafka_cluster_name: "dpe-kafka",
      search_instance_name: "dpe-search",
    };
  if (state.cloudProvider === "azure")
    base.azure = {
      location: "eastus",
      resource_group_name: "rg-dpe-placeholder",
      vnet_name: "vnet-dpe",
      rdbms_server_name: "dpe-sql",
      rdbms_admin_username: "adminuser",
      rdbms_admin_password: { value_from_env: "DPE_RDBMS_PASSWORD" },
      storage_account_name: "dpestorage",
      kafka_namespace: "dpe-kafka",
      search_service_name: "dpesearch",
    };
  return base;
}
