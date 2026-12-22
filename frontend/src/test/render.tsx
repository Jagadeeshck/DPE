import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ROUTER_FUTURE } from "../routes";
import App from "../App";
import { ApiProvider } from "../api/client";
import type { DpeClient } from "../api/client";
import { createMockClient } from "../api/mockClient";
import type { MockOptions } from "../api/mockClient";
import { SessionProvider } from "../auth/SessionProvider";
import { ThemeProvider } from "../design";

export function renderApp(
  route = "/",
  options: MockOptions = { signedIn: true },
  overrides: Partial<DpeClient> = {},
) {
  const client: DpeClient = { ...createMockClient(options), ...overrides };
  const result = render(
    <ThemeProvider>
      <ApiProvider client={client}>
        <SessionProvider>
          <MemoryRouter initialEntries={[route]} future={ROUTER_FUTURE}>
            <App />
          </MemoryRouter>
        </SessionProvider>
      </ApiProvider>
    </ThemeProvider>,
  );
  return { ...result, client };
}
