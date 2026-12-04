import type { ComponentType, ReactNode } from "react";

/** The card every Summary block sits in: a coloured header band (title, icon, optional pill and action on the right) over a white body.
 * `navy` is the standard header; `teal` is the Cash Position header. Presentation only - it holds no data. */
export function DashCard({
  title,
  icon: Icon,
  tone = "navy",
  action,
  pill,
  className = "",
  children,
}: {
  title: string;
  icon: ComponentType<{ size?: number; "aria-hidden"?: boolean }>;
  tone?: "navy" | "teal";
  action?: ReactNode;
  pill?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={`dash-card2 dash-card2-${tone} ${className}`.trim()}>
      <header className="dash-card2-head">
        <h2>
          <Icon size={18} aria-hidden />
          <span>{title}</span>
        </h2>
        {pill ? <span className="dash-card2-pill">{pill}</span> : null}
        {action ? <div className="dash-card2-action">{action}</div> : null}
      </header>
      <div className="dash-card2-body">{children}</div>
    </section>
  );
}
