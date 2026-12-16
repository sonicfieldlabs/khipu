import { useEffect, useState } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import {
  itemLabel,
  itemOrigin,
  lineAction,
  lineStateText,
  type Line,
  type LineItem,
} from "./listen";

/**
 * Everything that waits in the line, in order, with "Next" and "Remove" (DESIGN.md §13.4).
 * States are words, never colour alone.
 */
export function LineList({
  line,
  limit,
  onChanged,
  actions = true,
}: {
  line: Line;
  limit?: number;
  onChanged: () => void;
  actions?: boolean;
}) {
  const [removing, setRemoving] = useState<LineItem | null>(null);
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const shown = limit ? line.waiting.slice(0, limit) : line.waiting;
  const valid =
    actions &&
    !!removing &&
    shown.some(
      (item) =>
        item.id === removing.id &&
        item.kind === removing.kind &&
        item.state === removing.state &&
        item.created_at === removing.created_at &&
        itemLabel(item) === itemLabel(removing),
    );
  useEffect(() => {
    if (!valid) setRemoving(null);
  }, [valid]);
  async function act(item: LineItem, action: "next" | "cancel") {
    if (pending || !actions) return;
    setPending(item.id);
    setError("");
    try {
      await lineAction(item.id, action);
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending("");
    }
  }
  return (
    <div className="line-list">
      {error && <p role="alert">{error}</p>}
      {pending && <p role="status">Updating the line…</p>}
      {shown.length === 0 ? (
        <p className="meta">Nothing waits in the line.</p>
      ) : (
        <ol>
          {shown.map((item, index) => (
            <li key={item.id} className="line-row">
              <span className="line-place mono">{index + 1}</span>
              <span className="line-what">
                <span className="line-label">{itemLabel(item)}</span>
                <span className="meta">
                  {item.kind === "session"
                    ? `session · ${item.summary?.timing ?? ""}`
                    : "a listening"}{" "}
                  · {itemOrigin(item)}
                </span>
              </span>
              <span className="status-chip">
                {item.next ? "Next · " : ""}
                {lineStateText[item.state] ?? item.state}
              </span>
              {actions && (
                <span className="line-actions">
                  {!item.next && (index > 0 || line.yielded.length > 0) && (
                    <button
                      type="button"
                      disabled={!!pending}
                      aria-label={"Next · " + itemLabel(item)}
                      onClick={() => void act(item, "next")}
                    >
                      Next
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={!!pending}
                    aria-label={"Remove · " + itemLabel(item)}
                    onClick={() => setRemoving(item)}
                  >
                    Remove
                  </button>
                </span>
              )}
            </li>
          ))}
        </ol>
      )}
      {limit && line.waiting.length > limit && (
        <p className="meta">
          {line.waiting.length - limit} more wait.{" "}
          <a href="/line">The whole line</a>
        </p>
      )}
      {line.agenda.length > 0 && (
        <p className="meta">
          Agenda:{" "}
          {line.agenda
            .slice(0, 3)
            .map(
              (a) =>
                `${new Date(a.due * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} · ${a.target ?? a.entry}`,
            )
            .join("; ")}
        </p>
      )}
      {valid && removing && (
        <ConfirmDialog
          title="Remove it from the line?"
          confirm="Remove"
          onCancel={() => setRemoving(null)}
          onConfirm={() => {
            const item = removing;
            setRemoving(null);
            void act(item, "cancel");
          }}
        >
          <p>
            “{itemLabel(removing)}” will not be heard. A sound it names stays
            where it is.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
