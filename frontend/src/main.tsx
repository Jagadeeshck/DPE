import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router";
import faviconUrl from "../../branding/favicon.svg?url";
import App from "./App";
import { ApiProvider } from "./api/client";
import { dpeClient } from "./api/dpeClient";
import { mockClient } from "./api/mockClient";
import { readOidcConfig } from "./auth/oidc/config";
import { OidcClient } from "./auth/oidc/oidcClient";
import { SessionProvider } from "./auth/SessionProvider";
import { ThemeProvider } from "./design";
import "./design/design.css";
import "./styles/app.css";

document.title = "DPE | KJC InfoTech";
let icon = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
if (!icon) {
  icon = document.createElement("link");
  icon.rel = "icon";
  document.head.appendChild(icon);
}
icon.type = "image/svg+xml";
icon.href = faviconUrl;

const client = import.meta.env.VITE_DPE_USE_MOCK === "true" ? mockClient : dpeClient;

const oidcConfig = readOidcConfig();
const oidc = oidcConfig ? new OidcClient(oidcConfig) : null;
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ThemeProvider>
      <ApiProvider client={client}>
        <SessionProvider oidc={oidc}>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </SessionProvider>
      </ApiProvider>
    </ThemeProvider>
  </React.StrictMode>,
);
