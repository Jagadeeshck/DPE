import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useSession } from "../auth/SessionProvider";
import { Badge, Button, StatusBanner, notice, useTheme } from "../design";
import { AboutDialog } from "./AboutDialog";
import { Logo } from "./Logo";
import { NAV_ITEMS } from "./nav";

export function AppShell() {
  const { me, hasRole, signOut } = useSession();
  const { theme, toggle } = useTheme();
  const [aboutOpen, setAboutOpen] = useState(false);
  const items = NAV_ITEMS.filter((i) => hasRole(i.min));

  return (
    <div className="dpe-shell">
      <a className="dpe-skip-link" href="#main">
        Skip to main content
      </a>
      <header className="dpe-header">
        <Logo />
        <span className="dpe-header__product">DPE</span>
        <span className="dpe-header__spacer" />
        {me ? (
          <Badge tone="info">
            Tenant {me.tenant_id} · {me.role}
          </Badge>
        ) : null}
        <Button variant="ghost" onClick={toggle} aria-pressed={theme === "dark"}>
          {theme === "dark" ? "Dark theme" : "Light theme"}
        </Button>
        <Button variant="ghost" onClick={() => setAboutOpen(true)}>
          About
        </Button>
        <Button variant="ghost" onClick={signOut}>
          Sign out
        </Button>
      </header>
      <div className="dpe-shell__body">
        <nav className="dpe-nav" aria-label="Primary">
          <ul>
            {items.map((i) => (
              <li key={i.to}>
                <NavLink to={i.to} end={i.to === "/"} className="dpe-nav__link">
                  {i.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <main id="main" className="dpe-main" tabIndex={-1}>
          {me?.tenant_status === "suspended" ? (
            <StatusBanner tone="warning">
              This tenant is suspended. The console is read-only until the tenant is reactivated.
            </StatusBanner>
          ) : null}
          <Outlet />
        </main>
      </div>
      <footer className="dpe-footer">{notice()}</footer>
      {aboutOpen ? <AboutDialog onClose={() => setAboutOpen(false)} /> : null}
    </div>
  );
}
