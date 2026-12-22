export function ValidationPanel({
  valid,
  errors,
}: {
  valid: boolean | null;
  errors: string[];
}) {
  return (
    <div>
      <h2>Validation</h2>
      {valid === null ? "Not run" : valid ? "Valid" : "Invalid"}
      {errors.map((e) => (
        <div key={e} className="error">
          {e}
        </div>
      ))}
    </div>
  );
}
