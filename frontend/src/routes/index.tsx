import type { ReactNode } from "react";
import { Link, Route, Routes } from "react-router";
import AuthCallbackPage from "../auth/oidc/AuthCallbackPage";
import { RequireRole } from "../auth/RequireRole";
import AdminLayout from "../features/admin/AdminLayout";
import AuthRealmsPage from "../features/admin/AuthRealmsPage";
import LocalUsersPage from "../features/admin/LocalUsersPage";
import RoleMappingsPage from "../features/admin/RoleMappingsPage";
import AuditPage from "../features/admin/AuditPage";
import ConnectionsPage from "../features/admin/ConnectionsPage";
import PoliciesPage from "../features/admin/PoliciesPage";
import SettingsPage from "../features/admin/SettingsPage";
import UsagePage from "../features/admin/UsagePage";
import UsersPage from "../features/admin/UsersPage";
import ChangeRequestDetailPage from "../features/governance/ChangeRequestDetailPage";
import ChangeRequestsPage from "../features/governance/ChangeRequestsPage";
import DriftPage from "../features/governance/DriftPage";
import FreezesPage from "../features/governance/FreezesPage";
import GovernanceLayout from "../features/governance/GovernanceLayout";
import ProfilesPage from "../features/governance/ProfilesPage";
import CatalogPage from "../features/connectors/CatalogPage";
import ConnectorsLayout from "../features/connectors/ConnectorsLayout";
import GrantsPage from "../features/connectors/GrantsPage";
import PluginsPage from "../features/connectors/PluginsPage";
import RequestDetailPage from "../features/connectors/RequestDetailPage";
import RequestsPage from "../features/connectors/RequestsPage";
import RequestWizardPage from "../features/connectors/RequestWizardPage";
import ReviewsPage from "../features/connectors/ReviewsPage";
import ApprovalsPage from "../features/approvals/ApprovalsPage";
import DeliveryPage from "../features/delivery/DeliveryPage";
import SrePage from "../features/delivery/SrePage";
import IncidentDetailPage from "../features/incidents/IncidentDetailPage";
import IncidentsPage from "../features/incidents/IncidentsPage";
import { DataObsNotice } from "../features/monitor/DataObsNotice";
import InventoryPage from "../features/monitor/InventoryPage";
import LineagePage from "../features/monitor/LineagePage";
import MonitorLayout from "../features/monitor/MonitorLayout";
import PipelinesPage from "../features/monitor/PipelinesPage";
import QualityPage from "../features/monitor/QualityPage";
import ResourcePage from "../features/monitor/ResourcePage";
import StreamsPage from "../features/monitor/StreamsPage";
import { useObservabilityStatus } from "../features/monitor/useObservabilityStatus";
import type { DataObsView } from "../features/monitor/useObservabilityStatus";
import ProfilePage from "../features/profile/ProfilePage";
import HomePage from "../features/home/HomePage";
import RunPage from "../features/runs/RunPage";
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

/** Renders a DataObs-only view when the observability backend offers it, otherwise a notice. */
function DataObsRoute({ view, children }: { view: DataObsView; children: ReactNode }) {
  const obs = useObservabilityStatus();
  return obs.has(view) ? <>{children}</> : <DataObsNotice view={view} />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/signin" element={<SignInPage />} />
      <Route path="/auth/callback" element={<AuthCallbackPage />} />
      <Route
        element={
          <RequireRole>
            <AppShell />
          </RequireRole>
        }
      >
        <Route index element={<HomePage />} />
        <Route path="profile" element={<ProfilePage />} />
        <Route
          path="build"
          element={
            <RequireRole min="builder">
              <WizardPage />
            </RequireRole>
          }
        />
        <Route path="monitor" element={<MonitorLayout />}>
          <Route index element={<InventoryPage />} />
          <Route path="resources/:id" element={<ResourcePage />} />
          <Route path="streams" element={<StreamsPage />} />
          <Route
            path="pipelines"
            element={
              <DataObsRoute view="pipelines">
                <PipelinesPage />
              </DataObsRoute>
            }
          />
          <Route
            path="quality"
            element={
              <DataObsRoute view="quality">
                <QualityPage />
              </DataObsRoute>
            }
          />
          <Route
            path="lineage"
            element={
              <DataObsRoute view="lineage">
                <LineagePage />
              </DataObsRoute>
            }
          />
        </Route>
        <Route path="connectors" element={<ConnectorsLayout />}>
          <Route index element={<CatalogPage />} />
          <Route path="request" element={<RequestWizardPage />} />
          <Route path="requests" element={<RequestsPage />} />
          <Route path="requests/:id" element={<RequestDetailPage />} />
          <Route path="grants" element={<GrantsPage />} />
          <Route path="reviews" element={<ReviewsPage />} />
          <Route
            path="plugins"
            element={
              <RequireRole min="admin">
                <PluginsPage />
              </RequireRole>
            }
          />
        </Route>
        <Route path="delivery" element={<DeliveryPage />} />
        <Route path="sre" element={<SrePage />} />
        <Route path="incidents" element={<IncidentsPage />} />
        <Route path="incidents/:id" element={<IncidentDetailPage />} />
        <Route path="runs/:id" element={<RunPage />} />
        <Route
          path="approvals"
          element={
            <RequireRole min="approver">
              <ApprovalsPage />
            </RequireRole>
          }
        />
        <Route
          path="governance"
          element={
            <RequireRole min="approver">
              <GovernanceLayout />
            </RequireRole>
          }
        >
          <Route index element={<ProfilesPage />} />
          <Route path="change-requests" element={<ChangeRequestsPage />} />
          <Route path="change-requests/:id" element={<ChangeRequestDetailPage />} />
          <Route path="freezes" element={<FreezesPage />} />
          <Route path="drift" element={<DriftPage />} />
        </Route>
        <Route
          path="admin"
          element={
            <RequireRole min="admin">
              <AdminLayout />
            </RequireRole>
          }
        >
          <Route index element={<UsersPage />} />
          <Route path="realms" element={<AuthRealmsPage />} />
          <Route path="role-mappings" element={<RoleMappingsPage />} />
          <Route path="local-users" element={<LocalUsersPage />} />
          <Route path="connections" element={<ConnectionsPage />} />
          <Route path="policies" element={<PoliciesPage />} />
          <Route path="usage" element={<UsagePage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="audit" element={<AuditPage />} />
        </Route>
        <Route path="forbidden" element={<ForbiddenPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
