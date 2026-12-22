import type { ReactNode } from "react";

export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "info" }) {
  return <span className={`dpe-badge${tone === "info" ? " dpe-badge--info" : ""}`}>{children}</span>;
}
