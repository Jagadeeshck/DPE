import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "./App";
import { buildConfig, initialBuilderState } from "./state/builder";
import { mockClient } from "./api/mockClient";

describe("App", () => {
  it("renders", () => {
    render(<App />);
    expect(screen.getByText(/DPE Guided Platform Builder/)).toBeInTheDocument();
  });
  it("generates aws config without plaintext password", () => {
    const cfg = buildConfig(initialBuilderState);
    expect(JSON.stringify(cfg)).toContain("value_from_env");
    expect(JSON.stringify(cfg)).not.toContain("ci-test-password");
  });
  it("component selection updates config", () => {
    render(<App />);
    fireEvent.click(screen.getByText("Next"));
    fireEvent.click(screen.getByText("Next"));
    const spark = screen.getByLabelText(/Spark/);
    fireEvent.click(spark);
    fireEvent.click(screen.getByText("Next"));
    fireEvent.click(screen.getByText("Next"));
    expect(screen.getByText(/spark": true/)).toBeInTheDocument();
  });
  it("validation button calls client", async () => {
    render(<App />);
    for (let i = 0; i < 5; i++) fireEvent.click(screen.getByText("Next"));
    fireEvent.click(screen.getByText("Validate blueprint"));
    await waitFor(() =>
      expect(screen.getByText(/Valid|Invalid/)).toBeInTheDocument(),
    );
  });
  it("mock client returns successful validation", async () => {
    const r = await mockClient.validateBlueprint({
      cloud_provider: "aws",
      data_platforms: {},
    });
    expect(r.valid).toBe(true);
  });
  it("agent panel prod guidance", () => {
    render(<App />);
    fireEvent.change(screen.getByLabelText(/environment type/i), {
      target: { value: "prod" },
    });
    expect(screen.getByText(/approval will be required/i)).toBeInTheDocument();
  });
});
