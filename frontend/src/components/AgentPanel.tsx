import type { BuilderState } from "../api/types";
export function AgentPanel({ state }: { state: BuilderState }) {
  const tips = [
    "Secrets are configured using value_from_env and will not be stored in the UI.",
    "Object storage is recommended for data lake staging.",
  ];
  if (state.environmentType === "prod")
    tips.push(
      "You selected production; approval will be required before apply.",
    );
  if (state.components.elasticsearch && state.components.spark)
    tips.push("Search + Spark may increase cost.");
  return (
    <div>
      <h2>Guidance</h2>
      <ul>
        {tips.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
    </div>
  );
}
