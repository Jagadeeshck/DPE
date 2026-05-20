let pollCount = 0;
export const mockClient = {
  createProject: async () => ({ id: "proj-demo-123" }),
  validateBlueprint: async (config: Record<string, unknown>) => ({
    valid: Boolean(config.cloud_provider && config.data_platforms),
    errors: [],
  }),
  createPlan: async () => ({ id: "dep-demo-001", status: "queued" }),
  createApply: async () => ({ id: "dep-demo-apply", status: "queued" }),
  getDeployment: async () => ({
    deployment: { status: pollCount++ > 1 ? "succeeded" : "running" },
  }),
  getDeploymentLogs: async () => ({
    deployment_id: "dep-demo-001",
    logs: [
      "Planning deployment...",
      "Rendering terraform plan...",
      "Plan completed successfully",
    ],
  }),
};
