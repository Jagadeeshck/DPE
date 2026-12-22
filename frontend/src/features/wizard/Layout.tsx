import type { ReactNode } from "react";

export function Layout({
  children,
  side,
}: {
  children: ReactNode;
  side: ReactNode;
}) {
  return (
    <div className="layout">
      <section className="card" aria-label="Platform builder">
        {children}
      </section>
      <aside className="card" aria-label="Guidance">
        {side}
      </aside>
    </div>
  );
}
