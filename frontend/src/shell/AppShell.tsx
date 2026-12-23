import { useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useSession } from "../auth/SessionProvider";
import { Button, StatusBanner, notice, useTheme } from "../design";
import { AboutDialog } from "./AboutDialog";
import { CommandPalette } from "./CommandPalette";
import type { PaletteItem } from "./CommandPalette";
import { Logo } from "./Logo";
import { NAV_ITEMS } from "./nav";
import { TenantSwitcher } from "./TenantSwitcher";

export function AppShell() {
  const { me, hasRole, signOut, switchTenant, ssoAvailable } = useSession();
  const { theme, toggle } = useTheme();
  const [aboutOpen, setAboutOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const navigate = useNavigate();
  const items = NAV_ITEMS.filter((i) => hasRole(i.min));
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen(true);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  const paletteItems: PaletteItem[] = [
    ...items.map((i) => ({ id: `go-${i.to}`, label: `Go to ${i.label}`, run: () => navigate(i.to) })),
    { id: "toggle-theme", label: "Toggle theme", run: toggle },
    { id: "about", label: "About DPE", run: () => setAboutOpen(true) },
    { id: "sign-out", label: "Sign out", run: signOut },
  ];

  return (
    <div className="dpe-shell">
      <a className="dpe-skip-link" href="#main">
        Skip to main content
      </a>
      <header className="dpe-header">
        <Logo />
        <span className="dpe-header__product">DPE</span>
        <span className="dpe-header__spacer" />
        <Button variant="ghost" onClick={() => setPaletteOpen(true)} aria-keyshortcuts="Control+K Meta+K">
          Search (Ctrl+K)
        </Button>
        {me ? (
          <TenantSwitcher
            active={me}
            tenants={(me.memberships ?? []).map((m) => ({
              tenant_id: m.tenant_id,
              role: m.role,
              tenant_status: m.tenant_status,
              selectable: m.tenant_id === me.tenant_id || Boolean(m.oidc_issuer && m.oidc_client_id),
            }))}
            onSelect={ssoAvailable ? (id) => void switchTenant(id).catch(() => undefined) : undefined}
          />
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
        <Button
          className="dpe-nav-toggle"
          aria-expanded={navOpen}
          aria-controls="dpe-primary-nav"
          onClick={() => setNavOpen(!navOpen)}
        >
          Menu
        </Button>
        <nav id="dpe-primary-nav" className={`dpe-nav${navOpen ? " dpe-nav--open" : ""}`} aria-label="Primary">
          <ul>
            {items.map((i) => (
              <li key={i.to}>
                <NavLink to={i.to} end={i.to === "/"} className="dpe-nav__link" onClick={() => setNavOpen(false)}>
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
      {paletteOpen ? <CommandPalette items={paletteItems} onClose={() => setPaletteOpen(false)} /> : null}
      {aboutOpen ? <AboutDialog onClose={() => setAboutOpen(false)} /> : null}
    </div>
  );
}
