import { useId, useRef, type ReactNode } from "react";
import { useModalDialog } from "./dialog";

/**
 * Lineage and other long detail read from a selection (DESIGN.md §5: dialogs are for lineage,
 * confirmations and Inspect). It traps focus, closes with Esc, its button or a click outside, and
 * gives focus back to what opened it.
 */
export function DetailDialog({
  title,
  onClose,
  children,
}: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useModalDialog(ref);
  return (
    <dialog
      ref={ref}
      className="detail-dialog"
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === ref.current) onClose();
      }}
    >
      <header className="dialog-header">
        <h2 id={id}>{title}</h2>
        <button type="button" autoFocus onClick={onClose}>
          Close
        </button>
      </header>
      {children}
    </dialog>
  );
}
