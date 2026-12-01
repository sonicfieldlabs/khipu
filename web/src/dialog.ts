import { useEffect, useRef, type RefObject } from "react";

/** Native modal containment includes media controls and nested modal dialogs. */
export function useModalDialog(
  ref: RefObject<HTMLDialogElement | null>,
  open = true,
) {
  const trigger = useRef<HTMLElement | null>(
    typeof document === "undefined"
      ? null
      : (document.activeElement as HTMLElement | null),
  );
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog || !open) return;
    const active = document.activeElement as HTMLElement | null;
    if (active && !dialog.contains(active)) trigger.current = active;
    const escape = (event: KeyboardEvent) => {
      // Let the browser cancel this modal; outer inspector shortcuts must not also close.
      if (event.key === "Escape") event.stopPropagation();
    };
    dialog.addEventListener("keydown", escape);
    if (!dialog.open) dialog.showModal?.();
    return () => {
      dialog.removeEventListener("keydown", escape);
      dialog.close?.();
      if (trigger.current?.isConnected) trigger.current.focus();
    };
  }, [ref, open]);
}
