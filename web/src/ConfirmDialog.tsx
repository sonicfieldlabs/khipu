import { useEffect, useId, useRef, type ReactNode } from "react";
import { useModalDialog } from "./dialog";

/**
 * DESIGN.md §5: a destructive action asks in a dialog that names what will be lost. Cancel has
 * focus first, so Enter alone never confirms.
 */
export function ConfirmDialog({
  title,
  confirm,
  onConfirm,
  onCancel,
  children,
}: {
  title: string;
  confirm: string;
  onConfirm: () => void;
  onCancel: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useModalDialog(ref);
  const cancel = useRef(onCancel);
  cancel.current = onCancel;
  useEffect(() => {
    const dismiss = () => cancel.current();
    const events = [
      "offline",
      "pagehide",
      "popstate",
      "hashchange",
      "khipu-workspace-change",
    ];
    events.forEach((name) => window.addEventListener(name, dismiss));
    document.addEventListener("visibilitychange", dismiss);
    return () => {
      events.forEach((name) => window.removeEventListener(name, dismiss));
      document.removeEventListener("visibilitychange", dismiss);
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="confirm-dialog"
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        onCancel();
      }}
      onClick={(event) => {
        if (event.target === ref.current) onCancel();
      }}
    >
      <h2 id={id}>{title}</h2>
      <div className="confirm-body">{children}</div>
      <div className="confirm-actions">
        <button type="button" autoFocus onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className="danger" onClick={onConfirm}>
          {confirm}
        </button>
      </div>
    </dialog>
  );
}
