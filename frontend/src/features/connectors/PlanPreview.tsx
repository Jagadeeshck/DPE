/** Read-only, secret-free statements from AccessRequest.plan_preview. Rendered as text only. */
export function PlanPreview({ statements }: { statements?: string[] }) {
  return (
    <section aria-labelledby="plan-preview-title">
      <h3 id="plan-preview-title">Exact statements DPE will run</h3>
      {statements && statements.length ? (
        <pre className="dpe-code" aria-label="Plan preview statements">
          {statements.join("\n")}
        </pre>
      ) : (
        <p>no data</p>
      )}
    </section>
  );
}
