import { useState } from "react";
import { inscriptionApi } from "./inscriptions";
import { usePrivateAction, usePrivateResult } from "./usePrivateRead";

const uses = [
  "read",
  "read_metadata",
  "execute",
  "retain",
  "retain_metadata",
  "disclose_local",
  "disclose_external",
  "export",
  "export_public",
  "forget",
];
export function MaterialTermsEditor({ termsRef }: { termsRef: string }) {
  const [basis, setBasis] = useState("");
  const [actions, setActions] = useState<string[]>([]);
  const checked = usePrivateResult<{
    revision: string;
    active: boolean;
    actions: string[];
  }>();
  const action = usePrivateAction();
  const [notice, setNotice] = useState("");
  return (
    <details className="inscription-terms">
      <summary>Owner uses for {termsRef || "the selected material"}</summary>
      <p>
        Declare only uses you can authorize. These operational grants do not
        establish a license or acceptance by another party. Creating or changing
        a grant requires access on this computer.
      </p>
      <div className="inscription-actions">
        <button
          disabled={!termsRef || action.busy}
          onClick={() =>
            void action.run(async (signal) => {
              checked.clear();
              setNotice("");
              const current = await inscriptionApi(
                "/inscriptions/terms/" + encodeURIComponent(termsRef),
                { signal },
              );
              signal.throwIfAborted();
              if (current) {
                checked.retain(current);
                setActions(current.actions);
              } else {
                setActions([]);
                setNotice(
                  "No current declaration. Select the uses you can authorize.",
                );
              }
            })
          }
        >
          Read current uses
        </button>
      </div>
      {checked.value && (
        <p className="mono">
          {checked.value.active ? "Current" : "Revoked"} ·{" "}
          {checked.value.revision}
        </p>
      )}
      <fieldset className="inscription-uses">
        <legend>Permitted actions</legend>
        {uses.map((use) => (
          <label className="inscription-use" key={use}>
            <input
              type="checkbox"
              checked={actions.includes(use)}
              onChange={(event) => {
                setActions((current) =>
                  event.target.checked
                    ? [...current, use]
                    : current.filter((item) => item !== use),
                );
              }}
            />
            {use.replaceAll("_", " ")}
          </label>
        ))}
      </fieldset>
      <label>
        Basis for the owner declaration
        <textarea
          rows={2}
          value={basis}
          onChange={(event) => setBasis(event.target.value)}
        />
      </label>
      <button
        disabled={!termsRef || !basis || action.busy}
        onClick={() =>
          void action.run(async (signal) => {
            const value = await inscriptionApi(
              "/inscriptions/terms/" + encodeURIComponent(termsRef),
              {
                method: "PUT",
                signal,
                body: {
                  actions,
                  basis,
                  expected_revision: checked.value?.revision ?? null,
                },
              },
            );
            signal.throwIfAborted();
            checked.retain(value);
            setNotice("Owner uses recorded for this exact terms reference.");
          })
        }
      >
        Declare selected uses
      </button>
      {notice && <p role="status">{notice}</p>}
      {action.error && <p role="alert">{action.error}</p>}
    </details>
  );
}
