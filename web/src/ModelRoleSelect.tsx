import type { ReactNode } from "react";

/**
 * One shared role selector (plan §5.2). Quick Setup, the Models section and the
 * matching Stack section render the same select for the same setting, so a
 * change on one screen is the same change everywhere; no per-screen save.
 */
export function ModelRoleSelect({
  label,
  value,
  onChange,
  children,
  options,
  disabled = false,
  hint,
  shared = true,
  detail,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  children?: ReactNode;
  options?: {
    value: string;
    label: string;
    disabled?: boolean;
    title?: string;
  }[];
  disabled?: boolean;
  hint?: string;
  shared?: boolean;
  detail?: ReactNode;
}) {
  return (
    <label>
      {label}
      {shared && <small className="shared-chip">Shared</small>}
      <select
        value={value}
        disabled={disabled}
        aria-describedby={hint}
        onChange={(event) => onChange(event.target.value)}
      >
        {children ??
          options?.map((option) => (
            <option
              key={option.value}
              value={option.value}
              disabled={option.disabled}
              title={option.title}
            >
              {option.label}
            </option>
          ))}
      </select>
      {detail}
    </label>
  );
}
