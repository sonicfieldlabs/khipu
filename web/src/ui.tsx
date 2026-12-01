import type { ReactNode } from "react";

/** Section title with right-aligned actions and an optional status chip. */
export function SectionHeading({
  id,
  title,
  level = 2,
  status,
  actions,
}: {
  id: string;
  title: string;
  level?: 2 | 3;
  status?: ReactNode;
  actions?: ReactNode;
}) {
  const Tag = level === 2 ? "h2" : "h3";
  return (
    <div className="section-heading">
      <div className="section-heading-title">
        <Tag id={id}>{title}</Tag>
        {status}
      </div>
      {actions && <div className="section-heading-actions">{actions}</div>}
    </div>
  );
}

/** Collapsed explanatory copy; the design keeps evidence limits available, not loud. */
export function Help({
  summary = "About this section",
  children,
}: {
  summary?: string;
  children: ReactNode;
}) {
  return (
    <details className="help">
      <summary>{summary}</summary>
      <div className="help-body">{children}</div>
    </details>
  );
}

export function StatusChip({
  children,
  active = false,
  tone,
}: {
  children: ReactNode;
  active?: boolean;
  tone?: "alert" | "caution" | "muted";
}) {
  return (
    <span className="status-chip" data-active={active} data-tone={tone}>
      {children}
    </span>
  );
}

/** A one-line reason under a disabled primary action. */
export function Reason({ children }: { children: ReactNode }) {
  if (!children) return null;
  return <p className="action-reason">{children}</p>;
}

/** The top of a page's content (DESIGN.md §6): its title, a mono line of context, and actions. */
export function PageHead({
  title,
  sub,
  children,
}: {
  title: ReactNode;
  sub?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p className="page-sub">{sub}</p>}
      </div>
      {children && <div className="page-head-actions">{children}</div>}
    </header>
  );
}

/** DESIGN.md §5: a segmented choice, one radio per option, arrows to move between them. */
export function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (value: T) => void;
}) {
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map(([choice, text], index) => (
        <button
          key={choice}
          type="button"
          role="radio"
          aria-checked={value === choice}
          tabIndex={value === choice ? 0 : -1}
          onClick={() => onChange(choice)}
          onKeyDown={(event) => {
            const step = ["ArrowRight", "ArrowDown"].includes(event.key)
              ? 1
              : ["ArrowLeft", "ArrowUp"].includes(event.key)
                ? -1
                : 0;
            if (!step && !["Home", "End"].includes(event.key)) return;
            event.preventDefault();
            const next =
              event.key === "Home"
                ? 0
                : event.key === "End"
                  ? options.length - 1
                  : (index + step + options.length) % options.length;
            onChange(options[next][0]);
            const group = event.currentTarget.parentElement;
            requestAnimationFrame(() =>
              group
                ?.querySelectorAll<HTMLButtonElement>("button")
                [next]?.focus(),
            );
          }}
        >
          {text}
        </button>
      ))}
    </div>
  );
}
