import type { ReactNode } from "react";

export type DataStatus = "loading" | "empty" | "error" | "no-data" | "ready";

export function DataState({
  status,
  children,
  message,
}: {
  status: DataStatus;
  children?: ReactNode;
  message?: string;
}) {
  if (status === "ready") return <>{children}</>;
  if (status === "loading") {
    return (
      <div className="dpe-data-state" role="status">
        <span className="dpe-spinner" aria-hidden="true" />
        {message ?? "Loading"}
      </div>
    );
  }
  if (status === "error") {
    return (
      <div className="dpe-data-state dpe-data-state--error" role="alert">
        {message ?? "Something went wrong."}
      </div>
    );
  }
  if (status === "no-data") {
    return (
      <div className="dpe-data-state" role="status">
        {message ?? "no data"}
      </div>
    );
  }
  return (
    <div className="dpe-data-state" role="status">
      {message ?? "Nothing to show yet."}
    </div>
  );
}
