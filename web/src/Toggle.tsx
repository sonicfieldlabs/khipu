export function Toggle({
  label,
  checked,
  onChange,
  disabled = false,
  detail,
  shared = false,
}: {
  label: string;
  checked: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
  detail?: string;
  /** Marks a setting that Quick Setup and a Stack section edit together. */
  shared?: boolean;
}) {
  return (
    <div className="toggle-control">
      <span>
        {label}
        {shared && (
          <small
            className="shared-chip"
            title="Shared with Quick Setup and the Stack sections"
          >
            Shared
          </small>
        )}
        {detail && <small>{detail}</small>}
      </span>
      <button
        type="button"
        role="switch"
        aria-label={label}
        aria-checked={checked}
        disabled={disabled}
        className="binary-toggle"
        onClick={() => onChange(!checked)}
      >
        <span className="toggle-track" aria-hidden="true">
          <span />
        </span>
        <span>{checked ? "On" : "Off"}</span>
      </button>
    </div>
  );
}
