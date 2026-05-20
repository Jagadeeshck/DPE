export function BlueprintPreview({
  config,
}: {
  config: Record<string, unknown>;
}) {
  return (
    <div>
      <h3>Blueprint Preview</h3>
      <p>
        Secrets use <code>value_from_env</code>.
      </p>
      <pre>{JSON.stringify(config, null, 2)}</pre>
    </div>
  );
}
