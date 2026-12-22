import { useMemo, useState } from "react";
import { ApiError, useClient } from "../../api/client";
import type { BuilderState } from "../../api/types";
import { useWritable } from "../../auth/SessionProvider";
import { AgentPanel } from "../../components/AgentPanel";
import { BlueprintPreview } from "../../components/BlueprintPreview";
import { CloudStep } from "../../components/CloudStep";
import { ComponentsStep } from "../../components/ComponentsStep";
import { DeploymentPanel } from "../../components/DeploymentPanel";
import { ProjectStep } from "../../components/ProjectStep";
import { RequirementsStep } from "../../components/RequirementsStep";
import { Stepper } from "../../components/Stepper";
import { ValidationPanel } from "../../components/ValidationPanel";
import { StatusBanner } from "../../design";
import { buildBlueprintInput, buildConfig, defaultRegion, initialBuilderState } from "../../state/builder";
import { Layout } from "./Layout";

export default function WizardPage() {
  const client = useClient();
  const writable = useWritable();
  const [step, setStep] = useState(0);
  const [state, setState] = useState<BuilderState>(initialBuilderState);
  const [valid, setValid] = useState<boolean | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [deploymentId, setDeploymentId] = useState("");
  const [status, setStatus] = useState("");
  const [logs, setLogs] = useState<string[]>([]);
  const [failure, setFailure] = useState("");
  const config = useMemo(() => buildConfig(state), [state]);

  const guard = async (fn: () => Promise<void>) => {
    setFailure("");
    try {
      await fn();
    } catch (e) {
      setFailure(e instanceof ApiError ? `${e.code}: ${e.message}` : "Request failed.");
    }
  };

  const runValidate = () =>
    guard(async () => {
      const r = await client.validateBlueprint(buildBlueprintInput(state, state.projectName, state.environmentName));
      setValid(r.valid);
      setErrors(r.errors.map((e) => `${e.component ?? "blueprint"}: ${e.message ?? "invalid"}`));
    });

  const runPlan = () =>
    guard(async () => {
      const project = await client.createProject(state.projectName);
      const env = await client.createEnvironment({
        name: state.environmentName,
        project_id: project.id,
        provider_id: state.cloudProvider,
        region: defaultRegion(state.cloudProvider),
        production: state.environmentType === "prod",
      });
      const bp = await client.createBlueprintVersion(buildBlueprintInput(state, project.id, env.id));
      const run = await client.planDeployment(bp.id, bp.version);
      setDeploymentId(run.id);
      const current = await client.getDeployment(run.id);
      const l = await client.getDeploymentLogs(run.id);
      setStatus(current.status);
      setLogs(l.map((x) => x.message));
    });

  return (
    <Layout side={<AgentPanel state={state} />}>
      <h1>DPE Guided Platform Builder</h1>
      {failure ? <StatusBanner tone="error">{failure}</StatusBanner> : null}
      <Stepper step={step} />
      {step === 0 && <ProjectStep state={state} setState={setState} />}{" "}
      {step === 1 && <CloudStep state={state} setState={setState} />}{" "}
      {step === 2 && <ComponentsStep state={state} setState={setState} />}{" "}
      {step === 3 && <RequirementsStep state={state} setState={setState} />}{" "}
      {step === 4 && <BlueprintPreview config={config} />}
      {step === 5 && (
        <>
          <ValidationPanel valid={valid} errors={errors} />
          <DeploymentPanel deploymentId={deploymentId} status={status} logs={logs} />
          <button onClick={runValidate} disabled={!writable}>
            Validate blueprint
          </button>
          <button onClick={runPlan} disabled={!writable}>
            Create plan
          </button>
        </>
      )}
      <div>
        <button onClick={() => setStep(Math.max(0, step - 1))}>Back</button>
        <button onClick={() => setStep(Math.min(5, step + 1))}>Next</button>
      </div>
    </Layout>
  );
}
