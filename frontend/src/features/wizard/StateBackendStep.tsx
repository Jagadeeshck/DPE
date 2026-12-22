import type { SecretRef, StateBackendInput } from "../../api/types";
import { Field } from "../../design";
export interface BackendDraft {
  strategy: StateBackendInput["strategy"];
  location: string;
  secretRef: SecretRef;
  /** "not bound", "active" or "failed", plus the verify outcome after a plan. */
  status: string;
}
export const initialBackend: BackendDraft = {
  strategy: "tenant_account",
  location: "",
  secretRef: { backend: "aws_secrets_manager", name: "", scope: "" },
  status: "not bound",
};
const BACKENDS: SecretRef["backend"][] = ["aws_secrets_manager", "gcp_secret_manager", "azure_key_vault", "env"];
export function StateBackendStep({
  draft,
  accountId,
  onChange,
}: {
  draft: BackendDraft;
  accountId: string;
  onChange: (d: BackendDraft) => void;
}) {
  const set = (patch: Partial<BackendDraft>) => onChange({ ...draft, ...patch });
  const setRef = (patch: Partial<SecretRef>) => set({ secretRef: { ...draft.secretRef, ...patch } });
  return (
    <div>
      <h2>State backend</h2>
      <Field label="Backend kind">
        <select value={draft.strategy} onChange={(e) => set({ strategy: e.target.value as BackendDraft["strategy"] })}>
          <option value="tenant_account">Tenant account bucket</option>
          <option value="tfc_workspace">Terraform Cloud workspace</option>
          <option value="platform_managed">Platform managed</option>
        </select>
      </Field>
      <Field label="Bucket or workspace" hint="Non-secret location only.">
        <input type="text" value={draft.location} onChange={(e) => set({ location: e.target.value })} />
      </Field>
      <fieldset>
        <legend>Credential reference</legend>
        <p className="dpe-field__hint">Enter where the credential is stored. Secret values are never entered here.</p>
        <Field label="Secret store">
          <select value={draft.secretRef.backend} onChange={(e) => setRef({ backend: e.target.value as SecretRef["backend"] })}>
            {BACKENDS.map((b) => (
              <option key={b} value={b}>
                {b}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Secret name">
          <input type="text" value={draft.secretRef.name} onChange={(e) => setRef({ name: e.target.value })} />
        </Field>
        <Field label="Secret scope">
          <input type="text" value={draft.secretRef.scope} onChange={(e) => setRef({ scope: e.target.value })} />
        </Field>
      </fieldset>
      <p>
        Verify status: {draft.status}.{" "}
        {accountId ? "The backend is bound and verified when the plan is created." : "Select an account to bind a backend."}
      </p>
    </div>
  );
}
