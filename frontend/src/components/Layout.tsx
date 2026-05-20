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
      <main className="card">{children}</main>
      <aside className="card">{side}</aside>
    </div>
  );
}
