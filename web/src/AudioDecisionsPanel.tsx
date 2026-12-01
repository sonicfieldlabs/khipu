import { useCallback, useEffect, useId, useState } from "react";
import { request } from "./api";

type State = {
  configured: boolean;
  available: boolean;
  model?: string | null;
  device?: string | null;
  settings: {
    contract: string;
    enabled: boolean;
    evidence_for_every_listening: boolean;
    every: number;
  };
};

/**
 * Oída's audio decision model (Qwen-Audio-3.1-Jev-Tiny on this computer): whether it answers,
 * and the owner's switches. A listening takes it with the routes "Auto" and "Auto, with speech".
 */
export function AudioDecisionsPanel() {
  const id = useId();
  const [state, setState] = useState<State | null>(null);
  const [every, setEvery] = useState("1");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      const value = await request<State>(
        "/api/owner/reasoning/audio-decisions",
        {
          fallback: "Audio decisions are unavailable",
        },
      );
      if (value?.settings?.contract !== "oida/audio-decision-settings/v1")
        throw new Error("This Oída has no audio decisions");
      setState(value);
      setEvery(String(value.settings.every));
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  async function save(changes: Partial<State["settings"]>) {
    setBusy(true);
    setError("");
    try {
      await request("/api/owner/reasoning/audio-decisions", {
        method: "PUT",
        body: changes,
        fallback: "The audio decision settings were not saved",
      });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      await load();
    }
  }
  if (!state)
    return <p role={error ? "alert" : undefined}>{error || "Reading…"}</p>;
  const s = state.settings;
  const n = Number(every);
  return (
    <div className="audio-decisions-panel">
      <p className="meta">
        {state.configured
          ? state.available
            ? `${state.model ?? "The model"} answers on ${state.device ?? "this computer"}.`
            : "Configured, but the model does not answer: an Auto listening is heard generally."
          : "Not configured: start it from the launcher (jev_python, jev_checkpoint, ports.jev)."}
      </p>
      <fieldset disabled={busy}>
        <legend>Audio decisions</legend>
        <label>
          <input
            type="checkbox"
            checked={s.enabled}
            onChange={(e) => void save({ enabled: e.target.checked })}
          />{" "}
          On: an Auto listening asks the model which route to take
        </label>
        <label>
          <input
            type="checkbox"
            checked={s.evidence_for_every_listening}
            onChange={(e) =>
              void save({ evidence_for_every_listening: e.target.checked })
            }
          />{" "}
          Ask on every listening too, as evidence for recursion (the route stays
          as chosen)
        </label>
        <label htmlFor={`${id}-every`}>Ask one listening in</label>
        <div className="audio-decisions-every">
          <input
            id={`${id}-every`}
            type="number"
            min={1}
            max={100}
            value={every}
            onChange={(e) => setEvery(e.target.value)}
          />
          <button
            type="button"
            disabled={!Number.isInteger(n) || n < 1 || n > 100 || n === s.every}
            onClick={() => void save({ every: n })}
          >
            Save
          </button>
        </div>
        <small>
          The answers are kept on each record as inferred evidence, with the
          model's name. Recursion reads them with any local decider.
        </small>
      </fieldset>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
