import { fireEvent, screen, waitFor } from "@testing-library/react";
import { buildBlueprintInput, buildConfig, initialBuilderState } from "./state/builder";
import { createMockClient } from "./api/mockClient";
import { renderApp } from "./test/render";

const build = () => renderApp("/build", { role: "builder", signedIn: true });

describe("App wizard at /build", () => {
  it("renders", async () => {
    build();
    expect(await screen.findByText(/DPE Guided Platform Builder/)).toBeInTheDocument();
  });

  it("generates aws config without plaintext password", () => {
    const cfg = buildConfig(initialBuilderState);
    expect(JSON.stringify(cfg)).toContain("value_from_env");
    expect(JSON.stringify(cfg)).not.toContain("ci-test-password");
  });

  it("component selection updates config", async () => {
    build();
    fireEvent.click(await screen.findByText("Next"));
    fireEvent.click(screen.getByText("Next"));
    const spark = screen.getByLabelText(/Spark/);
    fireEvent.click(spark);
    fireEvent.click(screen.getByText("Next"));
    fireEvent.click(screen.getByText("Next"));
    expect(screen.getByText(/spark": true/)).toBeInTheDocument();
  });

  it("validation button calls client", async () => {
    build();
    for (let i = 0; i < 5; i++) fireEvent.click(await screen.findByText("Next"));
    fireEvent.click(screen.getByText("Validate blueprint"));
    await waitFor(() => expect(screen.getByText(/^(Valid|Invalid)$/)).toBeInTheDocument());
  });

  it("create plan runs project, environment, blueprint and plan through the client", async () => {
    build();
    for (let i = 0; i < 5; i++) fireEvent.click(await screen.findByText("Next"));
    fireEvent.click(screen.getByText("Create plan"));
    await waitFor(() => expect(screen.getByText(/ID: run-/)).toBeInTheDocument());
  });

  it("mock client validates a blueprint and rejects unsupported components", async () => {
    const client = createMockClient({ signedIn: true });
    const ok = await client.validateBlueprint(buildBlueprintInput(initialBuilderState, "p", "e"));
    expect(ok.valid).toBe(true);
    const gcp = await client.validateBlueprint(
      buildBlueprintInput({ ...initialBuilderState, cloudProvider: "gcp" }, "p", "e"),
    );
    expect(gcp.valid).toBe(false);
    expect(gcp.errors.map((e) => e.component)).toContain("object_storage");
  });

  it("agent panel prod guidance", async () => {
    build();
    fireEvent.change(await screen.findByLabelText(/environment type/i), {
      target: { value: "prod" },
    });
    expect(screen.getByText(/approval will be required/i)).toBeInTheDocument();
  });
});
