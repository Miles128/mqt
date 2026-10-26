import type { ReactNode } from "react";

export function PageHeader({
  eyebrow,
  title,
  hint,
  actions,
}: {
  eyebrow?: string;
  title: string;
  hint?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div className="page-head-text">
        {eyebrow && <div className="eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {hint && <p>{hint}</p>}
      </div>
      {actions && <div className="page-head-actions">{actions}</div>}
    </header>
  );
}
