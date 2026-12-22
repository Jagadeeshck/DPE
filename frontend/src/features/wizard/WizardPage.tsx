import { useEffect, useMemo, useState } from "react";
import { ApiError, useClient } from "../../api/client";
import type { Account, Blueprint, BuilderState, Environment, ProviderInfo } from "../../api/types";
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
import { TopologyDiagram } from "../topology/TopologyDiagram";
import { EnvironmentStep } from "./EnvironmentStep";
import { Layout } from "./Layout";
import { ReviewStep } from "./ReviewStep";
import { StateBackendStep, initialBackend } from "./StateBackendStep";
import type { BackendDraft } from "./StateBackendStep";

const LAST_STEP = 8;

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
  const [providers, setProviders] = useState<ProviderInfo[] | undefined>(undefined);
  const [environments, setEnvironments] = useState<Environment[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [envId, setEnvId] = useState("");
  const [accountId, setAccountId] = useState("");
  const [backend, setBackend] = useState<BackendDraft>(initialBackend);
  const [blueprint, setBlueprint] = useState<Blueprint | null>(null);
  useEffect(() => {
    let cancelled = false;
    Promise.all([client.listProviders(), client.listEnvironments(), client.listAccounts()])
      .then(([p, e, a]) => {
        if (cancelled) return;
        setProviders(p);
        setEnvironments(e);
        setAccounts(a);
      })
      .catch(() => !cancelled && setFailure("Could not load providers, environments or accounts."));
    return () => {
      cancelled = true;
    };
  }, [client]);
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
      const r = await client.validateBlueprint(buildBlueprintInput(state, state.projectName, state.environmentName, providers));
      setValid(r.valid);
      setErrors(r.errors.map((e) => `${e.component ?? "blueprint"}: ${e.message ?? "invalid"}`));
    });

  const runPlan = () =>
    guard(async () => {
      const existing = environments.find((e) => e.id === envId);
      let projectId: string;
      let environmentId: string;
      if (existing) {
        projectId = existing.project_id;
        environmentId = existing.id;
      } else {
        const project = await client.createProject(state.projectName);
        const env = await client.createEnvironment({
          name: state.environmentName,
          project_id: project.id,
          provider_id: state.cloudProvider,
          region: defaultRegion(state.cloudProvider),
          production: state.environmentType === "prod",
          account_id: accountId || undefined,
        });
        projectId = project.id;
        environmentId = env.id;
        setEnvironments((list) => [...list, env]);
        setEnvId(env.id);
      }
      if (accountId) {
        const sb = await client.putStateBackend(environmentId, {
          strategy: backend.strategy,
          account_id: accountId,
          config: {
            location: backend.location,
            ...(backend.secretRef.name ? { secret_ref: backend.secretRef } : {}),
          },
        });
        const check = await client.verifyStateBackend(sb.id);
        setBackend((b) => ({ ...b, status: `${sb.status}, verify ${check.ok ? "passed" : "failed"}` }));
      }
      const bp = await client.createBlueprintVersion(buildBlueprintInput(state, projectId, environmentId, providers));
      setBlueprint(bp);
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
      {step === 1 && <CloudStep state={state} setState={setState} providers={providers} />}{" "}
      {step === 2 && <ComponentsStep state={state} setState={setState} providers={providers} />}{" "}
      {step === 3 && <RequirementsStep state={state} setState={setState} />}{" "}
      {step === 4 && (
        <EnvironmentStep
          provider={state.cloudProvider}
          environments={environments}
          accounts={accounts}
          envId={envId}
          accountId={accountId}
          onChange={(n) => {
            setEnvId(n.envId);
            setAccountId(n.accountId);
          }}
        />
      )}
      {step === 5 && <StateBackendStep draft={backend} accountId={accountId} onChange={setBackend} />}
      {step === 6 && (
        <>
          <BlueprintPreview config={config} />
          <h3>Topology</h3>
          <TopologyDiagram
            nodes={buildBlueprintInput(state, state.projectName, state.environmentName, providers).components.map((c) => ({
              id: c.type,
              type: c.type,
              provider: state.cloudProvider,
            }))}
            health={{}}
          />
        </>
      )}
      {step === 7 && (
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
      {step === 8 && (
        <ReviewStep
          blueprint={blueprint}
          preview={buildBlueprintInput(state, state.projectName, state.environmentName, providers)}
          runId={deploymentId}
        />
      )}
      <div>
        <button onClick={() => setStep(Math.max(0, step - 1))}>Back</button>
        <button onClick={() => setStep(Math.min(LAST_STEP, step + 1))}>Next</button>
      </div>
    </Layout>
  );
}
