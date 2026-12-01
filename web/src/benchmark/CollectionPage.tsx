import { useState } from "react";

export type PageInfo = {
  offset: number;
  limit: number;
  total: number;
  has_more: boolean;
  cohort: string;
  unavailable: number;
  discovery_unavailable?: number;
  checked: number;
  invalid_locators: number;
  elapsed_ms: number;
};
export type PageCursor = { offset: number; cohort: string };
export type PageControl = {
  cursor: PageCursor;
  change: (cursor: PageCursor, replace?: boolean) => void;
};
export function usePage(control?: PageControl) {
  const [cursor, setCursor] = useState({ offset: 0, cohort: "", revision: 0 });
  const change = (next: PageCursor, replace = false) => {
    control?.change(next, replace);
    setCursor((v) => ({ ...next, revision: v.revision + 1 }));
  };
  return {
    ...cursor,
    ...(control?.cursor ?? {}),
    set: (p: PageCursor) => change(p),
    reset: () => change({ offset: 0, cohort: "" }, true),
  };
}
export function pageParams(
  page: { offset: number; cohort: string },
  prefix = "",
) {
  return page.offset
    ? {
        [`${prefix}offset`]: String(page.offset),
        [`${prefix}cohort`]: page.cohort,
      }
    : {};
}
export function pagedUrl(path: string, ...params: Record<string, string>[]) {
  const query = new URLSearchParams(Object.assign({}, ...params)).toString();
  return path + (query ? `?${query}` : "");
}
export default function CollectionPage({
  title,
  info,
  change,
  busy = false,
}: {
  title: string;
  info?: PageInfo | null;
  change: (p: { offset: number; cohort: string }) => void;
  busy?: boolean;
}) {
  if (!info)
    return (
      <button
        type="button"
        disabled={busy}
        onClick={() => change({ offset: 0, cohort: "" })}
      >
        Refresh {title}
      </button>
    );
  return (
    <nav className="benchmark-actions" aria-label={`${title} pages`}>
      <span>
        {title}: {info.total ? info.offset + 1 : 0}–
        {Math.min(info.offset + info.checked, info.total)} of {info.total} ·{" "}
        {info.unavailable} unavailable on this page
        {info.discovery_unavailable
          ? ` · ${info.discovery_unavailable} unavailable or unchecked during filtering; matches are partial`
          : ""}
        {info.invalid_locators
          ? ` · ${info.invalid_locators} invalid locators`
          : ""}
      </span>
      <button
        type="button"
        disabled={busy || info.offset === 0}
        onClick={() =>
          change({
            offset: Math.max(0, info.offset - info.limit),
            cohort: info.cohort,
          })
        }
      >
        Previous {title}
      </button>
      <button
        type="button"
        disabled={busy || !info.has_more}
        onClick={() =>
          change({ offset: info.offset + info.checked, cohort: info.cohort })
        }
      >
        Next {title}
      </button>
      <button
        type="button"
        disabled={busy}
        onClick={() => change({ offset: 0, cohort: "" })}
      >
        Refresh {title}
      </button>
    </nav>
  );
}
