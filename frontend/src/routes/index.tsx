import { Link, Route, Routes } from "react-router-dom";
import { RequireRole } from "../auth/RequireRole";
import HomePage from "../features/home/HomePage";
import WizardPage from "../features/wizard/WizardPage";
import { AppShell } from "../shell/AppShell";
import { SignInPage } from "../shell/SignInPage";

function ForbiddenPage() {
  return (
    <>
      <h1>Not permitted</h1>
      <p>Your role does not allow access to this page. Ask a tenant admin if you need it.</p>
      <Link to="/">Back to home</Link>
    </>
  );
}

function NotFoundPage() {
  return (
    <>
      <h1>Page not found</h1>
      <Link to="/">Back to home</Link>
    </>
  );
}

export const ROUTER_FUTURE = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/signin" element={<SignInPage />} />
      <Route
        element={
          <RequireRole>
            <AppShell />
          </RequireRole>
        }
      >
        <Route index element={<HomePage />} />
        <Route
          path="build"
          element={
            <RequireRole min="builder">
              <WizardPage />
            </RequireRole>
          }
        />
        <Route path="forbidden" element={<ForbiddenPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
