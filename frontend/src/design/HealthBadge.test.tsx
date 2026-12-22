import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HealthBadge } from "./components/HealthBadge";

describe("HealthBadge", () => {
  it("renders unknown and no data when there is no observation", () => {
    render(<HealthBadge />);
    expect(screen.getByText("unknown")).toBeInTheDocument();
    expect(screen.getByText("no data")).toBeInTheDocument();
    expect(screen.queryByText("healthy")).not.toBeInTheDocument();
  });

  it("always shows a text label and reveals evidence source and time", async () => {
    render(
      <HealthBadge
        health={{
          state: "degraded",
          evidence: [{ source: "dataobs", observed_at: "2026-01-15T10:00:00Z", metric: "lag" }],
        }}
      />,
    );
    expect(screen.getByText("degraded")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Evidence" }));
    expect(screen.getByText(/source dataobs, observed 2026-01-15T10:00:00Z/)).toBeInTheDocument();
  });
});
