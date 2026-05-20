import { useMemo, useState } from "react";
import { dpeClient } from "./api/dpeClient";
import { mockClient } from "./api/mockClient";
import type { BuilderState } from "./api/types";
import { AgentPanel } from "./components/AgentPanel";
import { BlueprintPreview } from "./components/BlueprintPreview";
import { CloudStep } from "./components/CloudStep";
import { ComponentsStep } from "./components/ComponentsStep";
import { DeploymentPanel } from "./components/DeploymentPanel";
import { Layout } from "./components/Layout";
import { ProjectStep } from "./components/ProjectStep";
import { RequirementsStep } from "./components/RequirementsStep";
import { Stepper } from "./components/Stepper";
import { ValidationPanel } from "./components/ValidationPanel";
import { buildConfig, initialBuilderState } from "./state/builder";
import "./styles/app.css";

const client =
  import.meta.env.VITE_DPE_USE_MOCK === "true" ? mockClient : dpeClient;
export default function App() {
  const [step, setStep] = useState(0);
  const [state, setState] = useState<BuilderState>(initialBuilderState);
  const [valid, setValid] = useState<boolean | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [deploymentId, setDeploymentId] = useState("");
  const [status, setStatus] = useState("");
  const [logs, setLogs] = useState<string[]>([]);
  const config = useMemo(() => buildConfig(state), [state]);
  const runValidate = async () => {
    const r = await client.validateBlueprint(config);
    setValid(r.valid);
    setErrors(r.errors.map((e) => `${e.field}: ${e.message}`));
  };
  const runPlan = async () => {
    const p = await client.createProject({
      name: state.projectName,
      description: "frontend mvp",
    });
    const d = await client.createPlan(p.id, config);
    setDeploymentId(d.id);
    const s = await client.getDeployment(d.id);
    const l = await client.getDeploymentLogs(d.id);
    setStatus(s.deployment.status);
    setLogs(l.logs);
  };
  return (
    <Layout side={<AgentPanel state={state} />}>
      <h1>DPE Guided Platform Builder</h1>
      <Stepper step={step} />
      {step === 0 && <ProjectStep state={state} setState={setState} />}{" "}
      {step === 1 && <CloudStep state={state} setState={setState} />}{" "}
      {step === 2 && <ComponentsStep state={state} setState={setState} />}{" "}
      {step === 3 && <RequirementsStep state={state} setState={setState} />}{" "}
      {step === 4 && <BlueprintPreview config={config} />}
      {step === 5 && (
        <>
          <ValidationPanel valid={valid} errors={errors} />
          <DeploymentPanel
            deploymentId={deploymentId}
            status={status}
            logs={logs}
          />
          <button onClick={runValidate}>Validate blueprint</button>
          <button onClick={runPlan}>Create plan</button>
        </>
      )}
      <div>
        <button onClick={() => setStep(Math.max(0, step - 1))}>Back</button>
        <button onClick={() => setStep(Math.min(5, step + 1))}>Next</button>
      </div>
    </Layout>
  );
}
