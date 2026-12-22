import { Providers, ModelChoice, useHarnesses } from "./HarnessControls";
import { budgetProblem, type Choice } from "./harness";
import { useEffect, useId, useState } from "react";
import {
  bytes,
  deleteSessionPreset,
  orderSummary,
  previewSession,
  putInLine,
  readChoices,
  readDecisionAdmissions,
  readSaved,
  readSentence,
  saveSessionPreset,
  type Choices,
  type DecisionAdmissions,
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
  inputId: string;
  form: "open" | "bounded" | "pulsed";
  hours: string;
  sounds: string;
  listen: string;
  every: string;
  whole: boolean;
  recursion: boolean;
  context: "session" | "workspace";
  decider: string;
  direct: Choice<"decision"> | null;
  external: boolean;
  model: string;
  deadline: number;
  tokens: number;
  leaseSeconds: string;
  preset: string;
  private: boolean;
};

const blank: Draft = {
  title: "",
  stations: [],
  pools: [],
  input: false,
  inputId: "default",
  form: "bounded",
  hours: "1",
  sounds: "",
  listen: "60",
  every: "300",
  whole: false,
  recursion: false,
  context: "session",
  decider: "akouo",
  direct: null,
  external: false,
  model: "",
  deadline: 120,
  tokens: 2048,
  leaseSeconds: "",
  preset: "",
  private: false,
};

function parseDecimal(v: string): number | null {
  const cleaned = v.trim().replace(",", ".");
  if (!cleaned) return null;
  const n = Number(cleaned);
  return Number.isFinite(n) ? n : null;
}

function fromOrder(o: SessionOrder, fallbackPreset: string): Draft {
  return {
    title: o.title ?? "",
    stations: o.sources?.radio?.stations ?? [],
    pools: (o.sources?.pools ?? []).map((p) => p.pool),
    input: (o.sources?.inputs?.length ?? 0) > 0,
    inputId: o.sources?.inputs?.[0]?.input ?? "default",
    form: o.timing?.form ?? "bounded",
    hours: o.timing?.hours != null ? String(o.timing.hours) : "",
    sounds: o.timing?.sounds != null ? String(o.timing.sounds) : "",
    listen:
      o.timing?.pulse?.listen_seconds != null
        ? String(o.timing.pulse.listen_seconds)
        : "60",
    every:
      o.timing?.pulse?.every_seconds != null
        ? String(o.timing.pulse.every_seconds)
        : "300",
    whole: o.hearing?.file?.mode === "whole",
    recursion: !!o.recursion?.enabled,
    context: o.recursion?.context === "workspace" ? "workspace" : "session",
    decider: o.recursion?.decider ?? "akouo",
    direct: o.recursion?.decision_harness
      ? {
          target: o.recursion.decision_harness,
          effort: o.recursion.decision_effort ?? "",
        }
      : null,
    model: o.recursion?.model_id ?? "",
    external: false,
    deadline: o.recursion?.decision_limits?.deadline_seconds ?? 120,
    tokens: o.recursion?.decision_limits?.max_output_tokens ?? 2048,
    leaseSeconds:
      o.recursion?.lease_seconds != null
        ? String(o.recursion.lease_seconds)
        : "",
    preset: o.listening?.preset || fallbackPreset,
    private: o.relay === "private",
  };
}

const externalDecider = (d: Draft) =>
  d.recursion &&
  (!!d.direct ||
    (d.decider.startsWith("provider:") &&
      ![
        "provider:akouo",
        "provider:rules",
        "provider:local_ecology",
        "provider:local_structured",
      ].includes(d.decider)));
function toOrder(d: Draft): SessionOrder {
  const lease = parseDecimal(d.leaseSeconds);
  return {
    title: d.title.trim() || "A session",
    sources: {
      ...(d.stations.length ? { radio: { stations: d.stations } } : {}),
      pools: d.pools.map((pool) => ({ pool })),
      inputs: d.input ? [{ input: d.inputId || "default" }] : [],
    },
    hearing: { file: { mode: d.whole ? "whole" : "first" } },
    timing:
      d.form === "open"
        ? { form: "open" }
        : d.form === "pulsed"
          ? {
              form: "pulsed",
              hours: parseDecimal(d.hours),
              pulse: {
                listen_seconds: parseDecimal(d.listen) || 60,
                every_seconds: parseDecimal(d.every) || 300,
              },
            }
          : {
              form: "bounded",
              hours: parseDecimal(d.hours),
              sounds: parseDecimal(d.sounds),
            },
    recursion: d.recursion
      ? {
          enabled: true,
          context: d.context,
          decider: d.direct
            ? "provider:" + d.direct.target.provider_id
            : d.decider,
          ...(externalDecider(d)
            ? {
                model_id: d.direct?.target.model_id ?? d.model.trim(),
                allow_external_text: d.external,
                allow_external_memory: d.external,
                allow_external_speech: d.external,
              }
            : {}),
          ...(d.direct
            ? {
                decision_harness: d.direct.target,
                decision_effort: d.direct.effort,
                decision_limits: {
                  deadline_seconds: d.deadline,
                  max_output_tokens: d.tokens,
                },
              }
            : {}),
          ...(lease && lease >= 30 && d.stations.length
            ? { lease_seconds: Math.min(900, Math.round(lease)) }
            : {}),
        }
      : { enabled: false },
    listening: { preset: d.preset },
    relay: d.private ? "private" : "settings",
  };
}

function presetSlug(name: string): string {
  const base = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return base.length >= 2 ? base : "saved-order";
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
  const harnesses = useHarnesses();
  const [reviewed, setReviewed] = useState("");
  const [mode, setMode] = useState<Mode>("form");
  const [choices, setChoices] = useState<Choices | null>(null);
  const [saved, setSaved] = useState<SavedOrder[]>([]);
  const [admissions, setAdmissions] = useState<DecisionAdmissions | null>(null);
  const [draft, setDraft] = useState<Draft>(blank);
  const [sentence, setSentence] = useState("");
  const [direction, setDirection] = useState<Direction | null>(null);
  const [order, setOrder] = useState<SessionOrder | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [placed, setPlaced] = useState("");
  const reloadSaved = (signal?: AbortSignal) =>
    readSaved(signal)
      .then(setSaved)
      .catch(() => {});
  useEffect(() => {
    const controller = new AbortController();
    readChoices(controller.signal)
      .then((value) => {
        setChoices(value);
        setDraft((d) => ({
          ...d,
          preset: d.preset || value.presets[0]?.id || "",
          inputId:
            d.inputId === "default" && value.inputs?.[0]?.id
              ? value.inputs[0].id
              : d.inputId,
        }));
      })
      .catch(() =>
        setChoices({
          presets: [],
          pools: [],
          stations: [],
          inputs: [],
          providers: [],
        }),
      );
    void reloadSaved(controller.signal);
    readDecisionAdmissions(controller.signal)
      .then(setAdmissions)
      .catch(() => {});
    return () => controller.abort();
  }, []);
  const change = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch, external: patch.external ?? false }));
    setReviewed("");
    setPreview(null);
    setOrder(null);
    setPlaced("");
  };
  async function look(next: SessionOrder) {
    setReviewed("");
    if (compact && next.recursion?.allow_external_text) {
      setError("Open Sessions on the station to review an external decider.");
      return;
    }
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
    if (
      !order ||
      !preview ||
      (order.recursion?.allow_external_text && preview.digest !== reviewed)
    )
      return;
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
                <li key={s.id} className="line-row">
                  <button type="button" onClick={() => void look(s.order)}>
                    {s.name}
                  </button>
                  <button
                    type="button"
                    disabled={!!busy}
                    onClick={async () => {
                      setBusy("Removing saved order…");
                      setError("");
                      try {
                        await deleteSessionPreset(s.id);
                        await reloadSaved();
                      } catch (e) {
                        setError((e as Error).message);
                      } finally {
                        setBusy("");
                      }
                    }}
                  >
                    Delete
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
            {draft.input && (choices?.inputs?.length ?? 0) > 0 && (
              <>
                <label htmlFor={field("input-device")}>Input device</label>
                <select
                  id={field("input-device")}
                  value={draft.inputId}
                  onChange={(e) => change({ inputId: e.target.value })}
                >
                  <option value="default">Default input</option>
                  {(choices?.inputs ?? []).map((dev) => (
                    <option key={dev.id} value={dev.id}>
                      {dev.label}
                    </option>
                  ))}
                </select>
              </>
            )}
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
                {!compact && !!harnesses?.allowances.length && <Providers />}
                {!compact &&
                  (!!harnesses?.allowances.length || draft.direct) && (
                    <div className="h-band">
                      <ModelChoice
                        role="decision"
                        label="Direct recursive decider"
                        selection={draft.direct}
                        empty="Use the station decider"
                        change={(direct) =>
                          change({ direct, decider: "akouo", model: "" })
                        }
                      />
                      {draft.direct && (
                        <>
                          <p>
                            One text decision between windows. Windows use the
                            listening preset. A stop or abstention ends the
                            session.
                          </p>
                          <div className="h-columns">
                            <label>
                              Deadline (seconds)
                              <input
                                type="number"
                                required
                                min={5}
                                max={900}
                                value={draft.deadline}
                                onChange={(e) =>
                                  change({ deadline: Number(e.target.value) })
                                }
                              />
                            </label>
                            <label>
                              Output tokens
                              <input
                                type="number"
                                required
                                min={64}
                                max={8192}
                                value={draft.tokens}
                                onChange={(e) =>
                                  change({ tokens: Number(e.target.value) })
                                }
                              />
                            </label>
                          </div>
                        </>
                      )}
                    </div>
                  )}
                {!draft.direct && (
                  <>
                    <label htmlFor={field("decider")}>Decider</label>
                    <select
                      id={field("decider")}
                      value={draft.decider}
                      onChange={(e) =>
                        change({ decider: e.target.value, model: "" })
                      }
                    >
                      <option value="akouo">AKOÚŌ</option>
                      <option value="rules">Rules</option>
                      <option value="local_planner">
                        The local planner
                        {admissions && !admissions.local_planner
                          ? " (not yet admitted)"
                          : ""}
                      </option>
                      {(choices?.providers ?? [])
                        .filter(
                          (p) =>
                            !compact ||
                            [
                              "akouo",
                              "rules",
                              "local_ecology",
                              "local_structured",
                            ].includes(p.id),
                        )
                        .map((p) => (
                          <option key={p.id} value={`provider:${p.id}`}>
                            Provider: {p.name}
                          </option>
                        ))}
                    </select>
                    {externalDecider(draft) && (
                      <label>
                        External model ID
                        <input
                          required
                          maxLength={255}
                          value={draft.model}
                          onChange={(e) => change({ model: e.target.value })}
                        />
                      </label>
                    )}
                  </>
                )}
                <label htmlFor={field("context")}>Decision context</label>
                <select
                  id={field("context")}
                  value={draft.context}
                  onChange={(e) =>
                    change({
                      context: e.target.value as "session" | "workspace",
                    })
                  }
                >
                  <option value="session">This session</option>
                  <option value="workspace">Workspace acoustic memory</option>
                </select>
                {externalDecider(draft) && (
                  <label>
                    <input
                      type="checkbox"
                      required
                      checked={draft.external}
                      onChange={(e) => change({ external: e.target.checked })}
                    />
                    Allow the selected decider to receive {draft.context}{" "}
                    account text, memory and possible speech content between
                    windows. The provider may retain text and use quota.
                  </label>
                )}
                {draft.stations.length > 0 && (
                  <>
                    <label htmlFor={field("lease")}>
                      Held live-window lease (re-listen on live stations)
                    </label>
                    <select
                      id={field("lease")}
                      value={draft.leaseSeconds}
                      onChange={(e) => change({ leaseSeconds: e.target.value })}
                    >
                      <option value="">Off (do not hold live audio)</option>
                      <option value="60">60 seconds</option>
                      <option value="120">120 seconds</option>
                      <option value="300">300 seconds</option>
                    </select>
                  </>
                )}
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
          <button
            type="submit"
            disabled={
              !!busy ||
              !draft.preset ||
              (externalDecider(draft) &&
                (!draft.external ||
                  !!(
                    draft.direct &&
                    (!draft.direct.effort ||
                      budgetProblem(
                        harnesses?.allowances.find(
                          (a) =>
                            a.harness_id === draft.direct?.target.harness_id,
                        ),
                      ))
                  )))
            }
          >
            Read the order
          </button>
          {!draft.preset && choices && (
            <p className="meta">
              Save a listening preset in{" "}
              <a href="/stack/quick-setup">Quick Setup</a> before ordering a
              session.
            </p>
          )}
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
          {order.recursion?.allow_external_text && (
            <label>
              <input
                type="checkbox"
                checked={reviewed === preview.digest}
                onChange={(e) =>
                  setReviewed(e.target.checked ? preview.digest : "")
                }
              />
              Confirm external text, memory and speech for this order and its
              selected context. A saved order keeps these settings.
            </label>
          )}
          <div className="session-actions">
            <button
              type="button"
              onClick={() => {
                if (mode !== "form" && order) {
                  setDraft(
                    fromOrder(order, choices?.presets[0]?.id ?? draft.preset),
                  );
                  setMode("form");
                }
                setPreview(null);
              }}
            >
              Edit
            </button>
            {!compact && (
              <button
                type="button"
                disabled={
                  !!busy ||
                  !!(
                    order.recursion?.allow_external_text &&
                    reviewed !== preview.digest
                  )
                }
                onClick={async () => {
                  const name = order.title.trim() || "Saved session";
                  const slug = presetSlug(name);
                  const existing = saved.find((s) => s.id === slug);
                  setBusy("Saving order…");
                  setError("");
                  try {
                    await saveSessionPreset(
                      slug,
                      name,
                      order,
                      existing?.revision ?? 0,
                    );
                    await reloadSaved();
                    setPlaced(`Saved “${name}” under Saved orders.`);
                  } catch (e) {
                    setError((e as Error).message);
                  } finally {
                    setBusy("");
                  }
                }}
              >
                Save order
              </button>
            )}
            <button
              type="button"
              className="primary"
              disabled={
                !!busy ||
                !!(
                  order.recursion?.allow_external_text &&
                  reviewed !== preview.digest
                )
              }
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
