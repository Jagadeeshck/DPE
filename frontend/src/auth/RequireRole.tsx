import { Navigate, useLocation } from "react-router-dom";
import type { ReactNode } from "react";
import type { Role } from "../api/types";
import { DataState } from "../design";
import { useSession } from "./SessionProvider";

/** Route guard. Hides UI only; the server enforces permissions. */
export function RequireRole({ min = "viewer", children }: { min?: Role; children: ReactNode }) {
  const { status, hasRole } = useSession();
  const location = useLocation();
  if (status === "loading") return <DataState status="loading" message="Loading session" />;
  if (status === "error") return <DataState status="error" message="Could not load your session." />;
  if (status === "signedOut") return <Navigate to="/signin" replace state={{ from: location.pathname }} />;
  if (!hasRole(min)) return <Navigate to="/forbidden" replace />;
  return <>{children}</>;
}
