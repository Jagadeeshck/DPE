export function DeploymentPanel({
  deploymentId,
  status,
  logs,
}: {
  deploymentId: string;
  status: string;
  logs: string[];
}) {
  return (
    <div>
      <h2>Deployment</h2>
      <div>ID: {deploymentId || "-"}</div>
      <div>
        Status: <span className="badge">{status || "-"}</span>
      </div>
      <pre>{logs.join("\n")}</pre>
      <button disabled>Apply requires approved successful plan.</button>
    </div>
  );
}
