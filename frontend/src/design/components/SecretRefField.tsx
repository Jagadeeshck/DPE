import { useId } from "react";
import type { SecretRef } from "../../api/types";
/** Backends offered in the console. `env` is for local development only and is not offered. */
export const SECRET_BACKENDS: Array<{ value: SecretRef["backend"]; label: string }> = [
  { value: "aws_secrets_manager", label: "AWS Secrets Manager" },
  { value: "gcp_secret_manager", label: "GCP Secret Manager" },
  { value: "azure_key_vault", label: "Azure Key Vault" },
];
const NAME_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_./-]{0,127}$/;
const VALUE_LIKE = /^(AKIA|ASIA|ghp_|gho_|github_pat_|sk-|xox[bap]-|eyJ)/;
/** Returns an error message when `name` is not a plausible reference name, or null when it is. */
export function validateSecretName(name: string): string | null {
  if (!name) return "Enter the name of the secret reference.";
  if (VALUE_LIKE.test(name) || !NAME_PATTERN.test(name))
    return "This looks like a secret value or has invalid characters. Enter only the reference name, for example dpe/aws-role.";
  return null;
}
export type SecretRefDraft = Pick<SecretRef, "backend" | "name">;
/**
 * Takes a reference (backend and name) only. The scope is the session tenant and is read-only.
 * There is no password input: raw secret values are never entered in the console.
 */
export function SecretRefField({
  label,
  value,
  scope,
  onChange,
  showError = false,
}: {
  label: string;
  value: SecretRefDraft;
  scope: string;
  onChange: (next: SecretRefDraft) => void;
  showError?: boolean;
}) {
  const base = useId();
  const error = showError ? validateSecretName(value.name) : null;
  return (
    <fieldset className="dpe-secretref">
      <legend>{label}</legend>
      <p className="dpe-field__hint">Store only a reference. The secret value stays in your secret manager.</p>
      <div className="dpe-field">
        <label className="dpe-field__label" htmlFor={`${base}-backend`}>{`${label} backend`}</label>
        <select
          id={`${base}-backend`}
          value={value.backend}
          onChange={(e) => onChange({ ...value, backend: e.target.value as SecretRef["backend"] })}
        >
          {SECRET_BACKENDS.map((b) => (
            <option key={b.value} value={b.value}>
              {b.label}
            </option>
          ))}
        </select>
      </div>
      <div className="dpe-field">
        <label className="dpe-field__label" htmlFor={`${base}-name`}>{`${label} name`}</label>
        <input
          id={`${base}-name`}
          type="text"
          autoComplete="off"
          spellCheck={false}
          value={value.name}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${base}-err` : undefined}
          onChange={(e) => onChange({ ...value, name: e.target.value })}
        />
        {error ? (
          <span id={`${base}-err`} className="dpe-field__error" role="alert">
            {error}
          </span>
        ) : null}
      </div>
      <div className="dpe-field">
        <label className="dpe-field__label" htmlFor={`${base}-scope`}>{`${label} scope`}</label>
        <input id={`${base}-scope`} type="text" value={scope} readOnly />
      </div>
    </fieldset>
  );
}
