export function Stepper({ step }: { step: number }) {
  const steps = [
    "Project",
    "Cloud",
    "Components",
    "Requirements",
    "Preview",
    "Validate & Plan",
  ];
  return (
    <div className="stepper">
      {steps.map((s, i) => (
        <span key={s} className={i === step ? "active" : ""}>
          {i + 1}. {s}
        </span>
      ))}
    </div>
  );
}
