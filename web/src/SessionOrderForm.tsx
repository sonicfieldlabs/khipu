import { useEffect, useId, useState } from "react";
import {
  bytes,
  orderSummary,
  previewSession,
  putInLine,
  readChoices,
  readSaved,
  readSentence,
  type Choices,
  type Direction,
  type Preview,
  type SavedOrder,
  type SessionOrder,
} from "./listen";
import { Segmented } from "./ui";

type Mode = "saved" | "form" | "words";
const MODES = [
  ["saved", "Saved"],
  ["form", "Form"],
  ["words", "In words"],
] as const;

type Draft = {
  title: string;
  stations: string[];
  pools: string[];
  input: boolean;
  form: "open" | "bounded" | "pulsed";
  hours: string;
  sounds: string;
  listen: string;
  every: string;
  whole: boolean;
  recursion: boolean;
  decider: string;
  preset: string;
  private: boolean;
};

const blank: Draft = {
  title: "",
  stations: [],
  pools: [],
  input: false,
  form: "bounded",
  hours: "1",
  sounds: "",
  listen: "60",
  every: "300",
  whole: false,
  recursion: false,
  decider: "akouo",
  preset: "",
  private: false,
};

function toOrder(d: Draft): SessionOrder {
  const number = (v: string) => (v.trim() ? Number(v) : null);
  return {
    title: d.title.trim() || "A session",
    sources: {
      ...(d.stations.length ? { radio: { stations: d.stations } } : {}),
      pools: d.pools.map((pool) => ({ pool })),
      inputs: d.input ? [{ input: "0" }] : [],
    },
    hearing: { file: { mode: d.whole ? "whole" : "first" } },
    timing:
      d.form === "open"
        ? { form: "open" }
        : d.form === "pulsed"
          ? {
              form: "pulsed",
              hours: number(d.hours),
              pulse: {
                listen_seconds: Number(d.listen) || 60,
                every_seconds: Number(d.every) || 300,
              },
            }
          : {
              form: "bounded",
              hours: number(d.hours),
              sounds: number(d.sounds),
            },
    recursion: d.recursion
      ? { enabled: true, context: "session", decider: d.decider }
      : { enabled: false },
    listening: { preset: d.preset },
    relay: d.private ? "private" : "settings",
  };
}

/**
 * The session order, three ways (DESIGN.md §13.6): a saved one, the form, or a sentence the local
 * planner reads. Nothing starts until "Put in line", the one primary action.
 */
export function SessionOrderForm({
  compact = false,
  workspace,
  onPlaced,
}: {
  compact?: boolean;
  workspace?: string | null;
  onPlaced?: () => void;
}) {
  const id = useId();
  const [mode, setMode] = useState<Mode>("form");
  const [choices, setChoices] = useState<Choices | null>(null);
  const [saved, setSaved] = useState<SavedOrder[]>([]);
  const [draft, setDraft] = useState<Draft>(blank);
  const [sentence, setSentence] = useState("");
  const [direction, setDirection] = useState<Direction | null>(null);
  const [order, setOrder] = useState<SessionOrder | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [placed, setPlaced] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    readChoices(controller.signal)
      .then((value) => {
        setChoices(value);
        setDraft((d) =>
          d.preset ? d : { ...d, preset: value.presets[0]?.id ?? "" },
        );
      })
      .catch(() => setChoices({ presets: [], pools: [], stations: [] }));
    readSaved(controller.signal)
      .then(setSaved)
      .catch(() => {});
    return () => controller.abort();
  }, []);
  const change = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }));
    setPreview(null);
    setOrder(null);
    setPlaced("");
  };
  async function look(next: SessionOrder) {
    setBusy("Reading the order…");
    setError("");
    setPlaced("");
    try {
      setOrder(next);
      setPreview(await previewSession(next));
    } catch (e) {
      setPreview(null);
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  async function read() {
    setBusy("The local planner is reading it…");
    setError("");
    setDirection(null);
    setPreview(null);
    try {
      const value = await readSentence(sentence);
      setDirection(value);
      if (value.valid) await look(value.order);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  async function place() {
    if (!order || !preview) return;
    setBusy("Putting it in the line…");
    setError("");
    try {
      const item = await putInLine(
        order,
        preview.digest,
        mode === "words" && direction ? direction.proposed : undefined,
      );
      setPlaced(
        item.state === "waiting_workspace"
          ? `It waits in the line of ${item.workspace}, until that workspace is open.`
          : "It is in the line and is heard in its turn.",
      );
      setPreview(null);
      onPlaced?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  const field = (name: string) => `${id}-${name}`;
  const toggle = (list: string[], value: string, on: boolean) =>
    on ? [...list, value] : list.filter((v) => v !== value);
  return (
    <div className={`session-order${compact ? " session-order-compact" : ""}`}>
      <Segmented
        label="How to order"
        value={mode}
        options={MODES}
        onChange={(m) => {
          setMode(m);
          setPreview(null);
          setOrder(null);
        }}
      />
      {workspace && (
        <p className="meta">
          In the workspace <strong>{workspace}</strong>. An order for another
          workspace waits in that workspace's line.
        </p>
      )}
      {mode === "saved" && (
        <div className="session-saved">
          {saved.length === 0 ? (
            <p className="meta">No saved orders yet.</p>
          ) : (
            <ul className="plain-list">
              {saved.map((s) => (
                <li key={s.id}>
                  <button type="button" onClick={() => void look(s.order)}>
                    {s.name}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {mode === "words" && (
        <div className="session-words">
          <label htmlFor={field("sentence")}>
            Say what to listen to, in Spanish or English
          </label>
          <textarea
            id={field("sentence")}
            rows={3}
            maxLength={500}
            value={sentence}
            onChange={(e) => setSentence(e.target.value)}
          />
          <button
            type="button"
            disabled={!sentence.trim() || !!busy}
            onClick={() => void read()}
          >
            Read it as an order
          </button>
          {direction && (
            <dl className="settings-facts">
              <div>
                <dt>Assumed</dt>
                <dd>{direction.assumed.join("; ") || "nothing"}</dd>
              </div>
              <div>
                <dt>Not placed</dt>
                <dd>{direction.unplaced.join("; ") || "none"}</dd>
              </div>
              {!direction.valid && (
                <div>
                  <dt>Problems</dt>
                  <dd role="alert">{direction.problems.join("; ")}</dd>
                </div>
              )}
            </dl>
          )}
        </div>
      )}
      {mode === "form" && (
        <form
          className="session-form"
          onSubmit={(e) => {
            e.preventDefault();
            void look(toOrder(draft));
          }}
        >
          <label htmlFor={field("title")}>Title</label>
          <input
            id={field("title")}
            value={draft.title}
            maxLength={120}
            onChange={(e) => change({ title: e.target.value })}
          />
          <fieldset>
            <legend>Sources</legend>
            {(choices?.pools ?? []).map((p) => (
              <label key={p.id}>
                <input
                  type="checkbox"
                  checked={draft.pools.includes(p.id)}
                  onChange={(e) =>
                    change({
                      pools: toggle(draft.pools, p.id, e.target.checked),
                    })
                  }
                />{" "}
                Pool {p.name}
                {p.files != null && <small> · {p.files} files</small>}
              </label>
            ))}
            <label>
              <input
                type="checkbox"
                checked={draft.input}
                onChange={(e) => change({ input: e.target.checked })}
              />{" "}
              The computer's input (the microphone or the interface)
            </label>
            <label htmlFor={field("stations")}>Stations</label>
            <select
              id={field("stations")}
              multiple
              size={compact ? 4 : 6}
              value={draft.stations}
              onChange={(e) =>
                change({
                  stations: Array.from(
                    e.target.selectedOptions,
                    (o) => o.value,
                  ),
                })
              }
            >
              {(choices?.stations ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name ?? s.id}
                  {s.place ? ` · ${s.place}` : ""}
                </option>
              ))}
            </select>
          </fieldset>
          <fieldset>
            <legend>Timing</legend>
            <Segmented
              label="Timing"
              value={draft.form}
              options={[
                ["bounded", "Bounded"],
                ["open", "Open"],
                ["pulsed", "Pulsed"],
              ]}
              onChange={(form) => change({ form })}
            />
            {draft.form !== "open" && (
              <>
                <label htmlFor={field("hours")}>Hours</label>
                <input
                  id={field("hours")}
                  inputMode="decimal"
                  value={draft.hours}
                  onChange={(e) => change({ hours: e.target.value })}
                />
              </>
            )}
            {draft.form === "bounded" && (
              <>
                <label htmlFor={field("sounds")}>Or so many sounds</label>
                <input
                  id={field("sounds")}
                  inputMode="numeric"
                  value={draft.sounds}
                  onChange={(e) => change({ sounds: e.target.value })}
                />
              </>
            )}
            {draft.form === "pulsed" && (
              <>
                <label htmlFor={field("listen")}>Listen for (seconds)</label>
                <input
                  id={field("listen")}
                  inputMode="numeric"
                  value={draft.listen}
                  onChange={(e) => change({ listen: e.target.value })}
                />
                <label htmlFor={field("every")}>Every (seconds)</label>
                <input
                  id={field("every")}
                  inputMode="numeric"
                  value={draft.every}
                  onChange={(e) => change({ every: e.target.value })}
                />
              </>
            )}
          </fieldset>
          <fieldset>
            <legend>How it listens</legend>
            <label htmlFor={field("preset")}>Listening preset</label>
            <select
              id={field("preset")}
              value={draft.preset}
              onChange={(e) => change({ preset: e.target.value })}
            >
              {(choices?.presets ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name ?? p.id}
                </option>
              ))}
            </select>
            <label>
              <input
                type="checkbox"
                checked={draft.whole}
                onChange={(e) => change({ whole: e.target.checked })}
              />{" "}
              Hear each file whole
            </label>
            <label>
              <input
                type="checkbox"
                checked={draft.recursion}
                onChange={(e) => change({ recursion: e.target.checked })}
              />{" "}
              Recursion: let a decider choose the next move
            </label>
            {draft.recursion && (
              <>
                <label htmlFor={field("decider")}>Decider</label>
                <select
                  id={field("decider")}
                  value={draft.decider}
                  onChange={(e) => change({ decider: e.target.value })}
                >
                  <option value="akouo">AKOÚŌ</option>
                  <option value="rules">Rules</option>
                  <option value="local_planner">The local planner</option>
                </select>
              </>
            )}
            <label>
              <input
                type="checkbox"
                checked={draft.private}
                onChange={(e) => change({ private: e.target.checked })}
              />{" "}
              Private: the relay hands nothing of this session
            </label>
          </fieldset>
          <button type="submit" disabled={!!busy || !draft.preset}>
            Read the order
          </button>
        </form>
      )}
      {busy && <p role="status">{busy}</p>}
      {error && <p role="alert">{error}</p>}
      {placed && <p role="status">{placed}</p>}
      {order && preview && (
        <section className="session-preview" aria-label="The order">
          <h3 className="micro-label">The order</h3>
          <dl className="settings-facts">
            {orderSummary(order).map(([term, value]) => (
              <div key={term}>
                <dt>{term}</dt>
                <dd>{value}</dd>
              </div>
            ))}
            <div>
              <dt>Expect</dt>
              <dd>
                ~{Math.round(preview.expect.listenings_per_hour)} listenings an
                hour · {bytes(preview.expect.disk_bytes)} of disk
              </dd>
            </div>
            {preview.sources.cannot.length > 0 && (
              <div>
                <dt>Cannot</dt>
                <dd>
                  {preview.sources.cannot
                    .map((c) => `${c.source}: ${c.reason}`)
                    .join("; ")}
                </dd>
              </div>
            )}
            <div>
              <dt>Ceiling</dt>
              <dd>{preview.ceiling.hours} hours</dd>
            </div>
          </dl>
          <div className="session-actions">
            <button type="button" onClick={() => setPreview(null)}>
              Edit
            </button>
            <button
              type="button"
              className="primary"
              disabled={!!busy}
              onClick={() => void place()}
            >
              Put in line
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
