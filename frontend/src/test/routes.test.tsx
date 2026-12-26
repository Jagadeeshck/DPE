import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Role } from "../api/types";
import { roleAtLeast } from "../auth/SessionProvider";
import routesSource from "../routes/index.tsx?raw";
import { expectNoAxeViolations } from "./axe";
import { setPrefersDark } from "./matchMedia";
import { renderApp } from "./render";
/** Every registered route with a concrete path and the minimum role the guard requires. */
const ROUTES: Array<[string, Role]> = [
  ["/", "viewer"],
  ["/build", "builder"],
  ["/monitor", "viewer"],
  ["/monitor/resources/res-es", "viewer"],
  ["/monitor/streams", "viewer"],
  ["/monitor/pipelines", "viewer"],
  ["/monitor/quality", "viewer"],
  ["/monitor/lineage", "viewer"],
  ["/delivery", "viewer"],
  ["/sre", "viewer"],
  ["/incidents", "viewer"],
  ["/incidents/inc-1", "viewer"],
  ["/runs/run-seed", "viewer"],
  ["/approvals", "approver"],
  ["/governance", "approver"],
  ["/governance/change-requests", "approver"],
  ["/governance/change-requests/cr-1", "approver"],
  ["/governance/freezes", "approver"],
  ["/governance/drift", "approver"],
  ["/admin", "admin"],
  ["/admin/realms", "admin"],
  ["/admin/role-mappings", "admin"],
  ["/admin/local-users", "admin"],
  ["/admin/connections", "admin"],
  ["/admin/policies", "admin"],
  ["/admin/usage", "admin"],
  ["/admin/settings", "admin"],
  ["/admin/audit", "admin"],
  ["/connectors", "viewer"],
  ["/connectors/request", "viewer"],
  ["/connectors/requests", "viewer"],
  ["/connectors/requests/ar-1", "viewer"],
  ["/connectors/grants", "viewer"],
  ["/connectors/reviews", "viewer"],
  ["/connectors/plugins", "admin"],
  ["/profile", "viewer"],
];
const ROLES: Role[] = ["viewer", "builder", "approver", "admin"];
async function settle() {
  await waitFor(() => expect(screen.queryByText(/^Loading/)).not.toBeInTheDocument());
}
describe("route table", () => {
  it("covers every path segment declared in routes/index.tsx", () => {
    const declared = [...routesSource.matchAll(/path="([^"]+)"/g)].map((m) => m[1]).filter((p) => p !== "*" && p !== "forbidden" && p !== "/signin" && p !== "/auth/callback");
    const listed = ROUTES.map(([p]) => p.split("/").filter(Boolean));
    const missing = declared.filter((d) => {
      const segs = d.split("/");
      return !listed.some((l) => segs.every((s, i) => s.startsWith(":") || l.includes(s) || (i === 0 && l[0] === s)));
    });
    expect(missing).toEqual([]);
  });
});
describe.each(ROLES)("role %s", (role) => {
  describe.each(ROUTES)("%s", (path, min) => {
    if (roleAtLeast(role, min)) {
      it.each([
        ["light", false],
        ["dark", true],
      ])("renders a heading with no axe violations in %s theme", async (_n, dark) => {
        setPrefersDark(dark);
        const { container } = renderApp(path, { role, signedIn: true });
        await screen.findAllByRole("heading", { level: 1 });
        await settle();
        expect(screen.queryByRole("heading", { name: "Not permitted" })).not.toBeInTheDocument();
        await expectNoAxeViolations(container);
      }, 20000);
    } else {
      it("shows the forbidden page", async () => {
        renderApp(path, { role, signedIn: true });
        expect(await screen.findByRole("heading", { name: "Not permitted" })).toBeInTheDocument();
      });
    }
  });
});
