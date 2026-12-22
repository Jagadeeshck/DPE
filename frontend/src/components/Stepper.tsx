export const STEPS = [
  "Project",
  "Cloud",
  "Components",
  "Requirements",
  "Environment & account",
  "State backend",
  "Preview",
  "Validate & Plan",
  "Review",
];
export function Stepper({ step }: { step: number }) {
  return (
    <div className="stepper">
      {STEPS.map((s, i) => (
        <span key={s} className={i === step ? "active" : ""} aria-current={i === step ? "step" : undefined}>
          {i + 1}. {s}
        </span>
      ))}
    </div>
  );
}
