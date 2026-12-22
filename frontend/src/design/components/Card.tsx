import type { ReactNode } from "react";

export function Card({
  title,
  children,
  as: Tag = "section",
  className = "",
}: {
  title?: ReactNode;
  children: ReactNode;
  as?: "section" | "div" | "aside";
  className?: string;
}) {
  return (
    <Tag className={`dpe-card ${className}`.trim()}>
      {title ? <h2 className="dpe-card__title">{title}</h2> : null}
      {children}
    </Tag>
  );
}
