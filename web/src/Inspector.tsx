import {
  useEffect,
  useId,
  useRef,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { Icon } from "./icons";

/** DESIGN.md §6: above 1100 px the inspector is a column; at 1100 px and below, a sheet. */
const SHEET = "(max-width: 1100px)";
const sheetQuery = () =>
  typeof window === "undefined" || !window.matchMedia
    ? null
    : window.matchMedia(SHEET);
function subscribe(change: () => void) {
  const query = sheetQuery();
  query?.addEventListener("change", change);
  return () => query?.removeEventListener("change", change);
}
export const useSheet = () =>
  useSyncExternalStore(
    subscribe,
    () => sheetQuery()?.matches ?? false,
    () => false,
  );

/**
 * The detail of one selection (DESIGN.md §6). It takes focus when it opens, closes with Esc or
 * its close button, and gives focus back to what opened it. As a sheet it is a modal dialog.
 */
export function Inspector({
  selection,
  title,
  meta,
  onClose,
  children,
}: {
  /** What is selected; the heading takes focus again when it changes. */
  selection: string;
  title: ReactNode;
  meta?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  const sheet = useSheet();
  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const root = useRef<HTMLElement | null>(null);
  const trigger = useRef<HTMLElement | null>(null);
  useEffect(
    () => () => {
      // Give focus back to the control that last opened a selection, if it is still there.
      if (trigger.current?.isConnected) trigger.current.focus();
    },
    [],
  );
  useEffect(() => {
    const active = document.activeElement as HTMLElement | null;
    if (active && !root.current?.contains(active)) trigger.current = active;
    if (sheet && dialog.current && !dialog.current.open)
      dialog.current.showModal?.();
    heading.current?.focus();
  }, [sheet, selection]);
  const body = (
    <>
      <header className="inspector-head">
        <div>
          <h2 id={id} ref={heading} tabIndex={-1}>
            {title}
          </h2>
          {meta && <p className="inspector-meta">{meta}</p>}
        </div>
        <button
          type="button"
          className="icon-button"
          onClick={onClose}
          aria-label="Close the inspector"
          title="Close the inspector"
        >
          <Icon name="close" />
        </button>
      </header>
      <div className="inspector-body">{children}</div>
    </>
  );
  if (sheet)
    return (
      <dialog
        ref={(node) => {
          dialog.current = node;
          root.current = node;
        }}
        className="inspector inspector-sheet"
        aria-labelledby={id}
        onKeyDown={(event) => {
          if (event.key === "Escape") event.stopPropagation();
        }}
        onCancel={(event) => {
          event.preventDefault();
          event.stopPropagation();
          onClose();
        }}
        onClick={(event) => {
          if (event.target === dialog.current) onClose();
        }}
      >
        {body}
      </dialog>
    );
  return (
    <aside
      ref={(node) => {
        root.current = node;
      }}
      className="inspector"
      aria-labelledby={id}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          if ((event.target as Element).closest("dialog")) return;
          event.stopPropagation();
          onClose();
        }
      }}
    >
      {body}
    </aside>
  );
}

/** A view with an inspector beside it: the column exists only while something is selected. */
export function Inspected({
  inspector,
  children,
}: {
  inspector: ReactNode | null;
  children: ReactNode;
}) {
  return (
    <div className="inspected" data-open={inspector ? "true" : undefined}>
      <div className="inspected-main">{children}</div>
      {inspector}
    </div>
  );
}

/** A row's own selection control: a button, so a keyboard reaches and presses it. */
export function SelectRow({
  selected,
  onSelect,
  children,
}: {
  selected: boolean;
  onSelect: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="link-button row-select"
      aria-pressed={selected}
      onClick={onSelect}
    >
      {children}
    </button>
  );
}
