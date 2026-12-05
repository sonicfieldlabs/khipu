import { useState } from "react";
import { arrivalNote, type Arrival } from "../arrivals";
import { decideArrival, writeArrivalNote } from "./remoteApi";
import { Confirmed, Notice, useAction } from "./remoteShared";

/**
 * The listener's note on an arrival. It is read here, and written, corrected or withdrawn until
 * a human account carries it; after that the account is a record and is not rewritten from this
 * page. A sound heard before its note was written is linked on request, once.
 */
export function ArrivalNote({
  arrival: given,
  onChanged,
}: {
  arrival: Arrival;
  onChanged?: () => void;
}) {
  const [saved, setSaved] = useState<Arrival | null>(null);
  // What this card saved, until the list brings a receipt as new or newer.
  const arrival =
    saved?.id === given.id &&
    (saved.updated_at ?? "") > (given.updated_at ?? "")
      ? saved
      : given;
  const action = useAction();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const text = arrivalNote(arrival);
  const account = arrival.note_account;
  const linked = account?.status === "linked";
  const heard = arrival.listenings.some((entry) => entry.record_id);
  const keep = (work: () => Promise<Arrival>) =>
    void action.run(async () => {
      setSaved(await work());
      setEditing(false);
      onChanged?.();
    });
  return (
    <div className="remote-note">
      {text ? (
        <p className="remote-text">
          <span className="remote-meta">Your note</span> {text}
        </p>
      ) : (
        !editing && <p className="remote-meta">No note on this sound.</p>
      )}
      {linked && (
        <p className="remote-meta">
          It is a human account linked to this sound's record, never a heard
          claim. It is not rewritten from here.
        </p>
      )}
      {!linked && account?.status === "failed" && (
        <p className="remote-meta">
          Not linked yet ({account.error ?? "Oída did not take it"}).
        </p>
      )}
      {!linked && text && !editing && (
        <p className="remote-meta">
          {heard
            ? "This sound was heard before the note was written. Link it to keep it as your account of that record."
            : "It becomes your account of this sound at its first listening that makes a record. Until then you can correct it."}
        </p>
      )}
      {editing && (
        <label className="remote-field">
          <span>Your note on this sound</span>
          <textarea
            rows={3}
            maxLength={1000}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
        </label>
      )}
      {!linked && (
        <div className="remote-actions">
          {editing ? (
            <>
              <button
                type="button"
                className="remote-button"
                disabled={action.busy || !draft.trim() || draft.trim() === text}
                onClick={() =>
                  keep(() => writeArrivalNote(arrival.id, draft.trim()))
                }
              >
                Save the note
              </button>
              <button
                type="button"
                className="remote-button"
                data-kind="quiet"
                disabled={action.busy}
                onClick={() => setEditing(false)}
              >
                Cancel
              </button>
            </>
          ) : (
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              disabled={action.busy}
              onClick={() => {
                setDraft(text);
                setEditing(true);
              }}
            >
              {text ? "Correct the note" : "Write a note"}
            </button>
          )}
          {text && !editing && (
            <Confirmed
              label="Withdraw the note"
              confirm="Withdraw it"
              tone="bad"
              disabled={action.busy}
              onConfirm={() => keep(() => writeArrivalNote(arrival.id, null))}
            />
          )}
          {text && heard && !editing && (
            <Confirmed
              label="Link it to the record"
              confirm="Link it: it is not changed after"
              disabled={action.busy}
              onConfirm={() =>
                keep(() => decideArrival(arrival.id, "link-note"))
              }
            />
          )}
        </div>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
    </div>
  );
}
