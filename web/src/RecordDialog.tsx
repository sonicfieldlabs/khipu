import { useModalDialog } from "./dialog";
import { useRef } from "react";
import type { Projection } from "./bundle";
export function download(name: string, value: unknown) {
  const href = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2) + "\n"], {
      type: "application/json",
    }),
  );
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}
export function RecordDialog({
  record,
  onClose,
}: {
  record: Projection;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useModalDialog(ref);
  return (
    <dialog
      ref={ref}
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }}
      aria-labelledby="record-title"
    >
      <header className="dialog-header">
        <h2 id="record-title">Public record</h2>
        <button autoFocus onClick={onClose}>
          Close
        </button>
      </header>
      <p>
        This approved metadata view omits raw listening accounts, private
        annotations and source paths.
      </p>
      <pre tabIndex={0} aria-label="Structured public record">
        {JSON.stringify(record, null, 2)}
      </pre>
      <button onClick={() => download("public-record.json", record)}>
        Download record JSON
      </button>
    </dialog>
  );
}
