import { cloneElement, useId } from "react";
import type { ReactElement } from "react";

/** Wraps one form control with a label, hint and error, wired by id and aria. */
export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  children: ReactElement<{ id?: string; "aria-describedby"?: string; "aria-invalid"?: boolean }>;
}) {
  const id = useId();
  const hintId = `${id}-hint`;
  const errId = `${id}-err`;
  const described = [hint ? hintId : "", error ? errId : ""].filter(Boolean).join(" ") || undefined;
  return (
    <div className="dpe-field">
      <label className="dpe-field__label" htmlFor={id}>
        {label}
      </label>
      {cloneElement(children, { id, "aria-describedby": described, "aria-invalid": error ? true : undefined })}
      {hint ? (
        <span id={hintId} className="dpe-field__hint">
          {hint}
        </span>
      ) : null}
      {error ? (
        <span id={errId} className="dpe-field__error" role="alert">
          {error}
        </span>
      ) : null}
    </div>
  );
}
