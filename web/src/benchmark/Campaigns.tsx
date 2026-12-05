import { useEffect, useRef, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import { label, readBenchmarkRoute, type ArtifactSelection } from "./state";
import type { Preset } from "./Presets";

type Campaign = {
  id: string;
  status: string;
  created_at: string;
  counts: Record<string, number>;
  plan_sha256: string;
  worker_active: boolean;
  configuration: { conditions: string[]; exercises: string[] };
  process_passes: number;
  trials?: {
    id: string;
    exercise: string;
    variant: string;
    condition: string;
    repetition: number;
    status: string;
    attempts: number;
    sealed_passes: number;
  }[];
  journal?: { events: number; head_sha256: string };
};
type Configuration = {
  suite?: string;
  deployment: string;
  exercises: string[];
  conditions: string[];
  seed: number;
  include_spontaneous: boolean;
  max_attempts: number;
};
type Preview = {
  sha256: string;
  runnable: boolean;
  reasons: string[];
  plan: {
    subject_invocations: number;
    process_passes: number;
    maximum_attempts: number;
    configuration: Configuration;
    qualification: unknown;
    trials: unknown[];
  };
};
const exercises = [
  "soundscape_to_text",
  "sound_matter",
  "acousmatic_contract",
  "fart",
];

export default function Campaigns({
  presetId = "",
  datasetId = "",
  selection,
}: {
  presetId?: string;
  datasetId?: string;
  selection?: ArtifactSelection;
}) {
  const [rows, setRows] = useState<Campaign[]>([]);
  const [unavailable, setUnavailable] = useState(0);
  const [qualification, setQualification] = useState<{
    live: { reasons: string[] };
  } | null>(null);
  const [configuration, setConfiguration] = useState<Configuration>({
    deployment: "khipu-conformance-v1",
    exercises,
    conditions: ["native"],
    seed: 0,
    include_spontaneous: true,
    max_attempts: 1,
  });
  const [preview, setPreview] = useState<Preview | null>(null);
  const [localSelected, setLocalSelected] = useState(
    () =>
      readBenchmarkRoute(window.location.pathname + window.location.search)
        .artifacts.campaign,
  );
  const selected = selection?.selected ?? localSelected;
  const setSelected = selection?.select ?? setLocalSelected;
  const [detail, setDetail] = useState<Campaign | null>(null);
  const [trial, setTrial] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [revision, setRevision] = useState(0);
  const action = useRef<AbortController | null>(null);
  const suspended = useRef(false);
  const previewKey = useRef("");
  const edited = useRef(false);
  const [preset, setPreset] = useState<Preset | null>(null);
  const [presetLoading, setPresetLoading] = useState(true);
  const [presetError, setPresetError] = useState("");
  useEffect(() => {
    action.current?.abort();
    setBusy(false);
    setTrial(null);
  }, [selected]);

  useEffect(() => {
    const controller = new AbortController();
    let resolved = false;
    setPresetLoading(true);
    setPresetError("");
    setPreset(null);
    setPreview(null);
    edited.current = false;
    const load = presetId
      ? benchmarkApi<Preset>(
          `/presets/${encodeURIComponent(presetId)}${datasetId ? `?dataset=${encodeURIComponent(datasetId)}` : ""}`,
          {
            signal: controller.signal,
          },
        ).then((preset) => ({ preset }))
      : benchmarkApi<{ preset: Preset | null }>("/presets/current", {
          signal: controller.signal,
        });
    void load
      .then((value) => {
        if (!controller.signal.aborted && !edited.current && value.preset) {
          setConfiguration(value.preset.configuration);
          setPreset(value.preset);
          setPreview(null);
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) setPresetError((e as Error).message);
      })
      .finally(() => {
        resolved = true;
        if (!controller.signal.aborted) setPresetLoading(false);
      });
    const clear = () => {
      controller.abort();
      setPreset(null);
      setPresetLoading(false);
      if (!resolved)
        setPresetError(
          "Preset loading was interrupted. Reopen Runs or choose a custom configuration.",
        );
    };
    const visibility = () => {
      if (document.visibilityState === "hidden") clear();
    };
    window.addEventListener("khipu-workspace-change", clear);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      controller.abort();
      window.removeEventListener("khipu-workspace-change", clear);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [presetId, datasetId]);

  useEffect(() => {
    let alive = true,
      reading = false;
    let request: AbortController | null = null;
    let lease: ReturnType<typeof setTimeout> | undefined;
    suspended.current = false;
    const clear = () => {
      request?.abort();
      action.current?.abort();
      reading = false;
      clearTimeout(lease);
      setRows([]);
      setDetail(null);
      setTrial(null);
      setPreview(null);
      setBusy(false);
    };
    const load = async () => {
      if (
        !alive ||
        reading ||
        suspended.current ||
        document.visibilityState === "hidden"
      )
        return;
      reading = true;
      const controller = new AbortController();
      request = controller;
      try {
        const [list, proof, current] = await Promise.all([
          benchmarkApi<{ campaigns: Campaign[]; unavailable: number }>(
            "/campaigns",
            { signal: controller.signal, timeout: 10000 },
          ),
          benchmarkApi<{ live: { reasons: string[] } }>("/qualification", {
            signal: controller.signal,
            timeout: 10000,
          }),
          selected
            ? benchmarkApi<Campaign>(`/campaigns/${selected}`, {
                signal: controller.signal,
                timeout: 10000,
              })
            : Promise.resolve(null),
        ]);
        if (!alive || controller.signal.aborted) return;
        setRows(list.campaigns);
        setUnavailable(list.unavailable);
        setQualification(proof);
        setDetail(current);
        setError("");
        clearTimeout(lease);
        lease = setTimeout(() => {
          setRows([]);
          setDetail(null);
          setTrial(null);
        }, 15000);
      } catch (e) {
        if (!controller.signal.aborted && alive) {
          setRows([]);
          setDetail(null);
          setTrial(null);
          setError((e as Error).message);
        }
      } finally {
        if (request === controller) reading = false;
      }
    };
    const visibility = () => {
      if (document.visibilityState === "hidden") clear();
      else void load();
    };
    const workspace = () => {
      suspended.current = true;
      clear();
      setError("Workspace changed; reopening Eval…");
    };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("khipu-workspace-change", workspace);
    void load();
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden") void load();
    }, 3000);
    return () => {
      alive = false;
      request?.abort();
      action.current?.abort();
      clearTimeout(lease);
      clearInterval(timer);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("khipu-workspace-change", workspace);
    };
  }, [selected, revision]);

  function update(change: Partial<Configuration>) {
    edited.current = true;
    setPreset(null);
    setConfiguration((c) => ({ ...c, ...change }));
    setPreview(null);
    previewKey.current = "";
  }
  async function perform(work: (signal: AbortSignal) => Promise<void>) {
    if (suspended.current || document.visibilityState === "hidden") return;
    action.current?.abort();
    const controller = new AbortController();
    action.current = controller;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await work(controller.signal);
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  function control(id: string, command: string) {
    void perform(async (signal) => {
      const value = await benchmarkApi<Campaign>(
        `/campaigns/${id}/${command}`,
        { method: "POST", signal },
      );
      if (!signal.aborted) {
        setSelected(id);
        setDetail(value);
        setTrial(null);
        setMessage(`${label(command)}: ${label(value.status)}`);
        setRevision((n) => n + 1);
      }
    });
  }
  return (
    <section aria-label="Controlled campaigns">
      <h2>Conformance campaigns</h2>
      {presetLoading && <p role="status">Resolving exercise preset…</p>}
      {presetError && (
        <div role="alert">
          <p>{presetError}</p>
          <button
            onClick={() => {
              edited.current = true;
              setPresetError("");
            }}
          >
            Use a custom configuration
          </button>
        </div>
      )}
      {preset && (
        <details open className="benchmark-detail">
          <summary>
            {preset.name} · preset v{preset.version}
          </summary>
          <p>
            Changes below create a custom configuration. Preview resolves the
            exact files, requests, limits and qualification before freezing.
          </p>
          <pre>{JSON.stringify(preset, null, 2)}</pre>
        </details>
      )}
      <p>
        Run the four exercise paths with an isolated synthetic subject. No
        model, provider or paid inference is used. Outputs test coordination and
        cannot establish listening quality.
      </p>
      <details>
        <summary>Live model qualification gates</summary>
        <ul>
          {qualification?.live.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      </details>
      <form
        className="benchmark-filters"
        onSubmit={(e) => {
          e.preventDefault();
          if (presetLoading || presetError) return;
          void perform(async (signal) => {
            setPreview(null);
            const value = await benchmarkApi<Preview>("/campaigns/preview", {
              body: configuration,
              signal,
            });
            if (!signal.aborted) {
              setPreview(value);
              previewKey.current = crypto.randomUUID();
            }
          });
        }}
      >
        <fieldset disabled={busy}>
          <legend>Exercises</legend>
          {exercises.map((id) => (
            <label key={id} className="benchmark-choice">
              <input
                type="checkbox"
                checked={configuration.exercises.includes(id)}
                onChange={(e) =>
                  update({
                    exercises: e.target.checked
                      ? [...configuration.exercises, id]
                      : configuration.exercises.filter((x) => x !== id),
                  })
                }
              />
              {label(id)}
            </label>
          ))}
        </fieldset>
        <label>
          Condition
          <select
            disabled={busy}
            value={
              configuration.conditions.length === 3
                ? "all"
                : configuration.conditions[0]
            }
            onChange={(e) =>
              update({
                conditions:
                  e.target.value === "all"
                    ? ["native", "guided", "instrumented"]
                    : [e.target.value],
              })
            }
          >
            <option value="native">Native</option>
            <option value="guided">Guided</option>
            <option value="instrumented">Instrumented</option>
            <option value="all">All three conditions</option>
          </select>
        </label>
        <label>
          Order seed
          <input
            type="number"
            min={0}
            max={2147483647}
            required
            disabled={busy}
            value={configuration.seed}
            onChange={(e) => update({ seed: Number(e.target.value) })}
          />
        </label>
        <label>
          Maximum attempts per pass
          <select
            disabled={busy}
            value={configuration.max_attempts}
            onChange={(e) => update({ max_attempts: Number(e.target.value) })}
          >
            {[1, 2, 3].map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <label className="benchmark-choice">
          <input
            type="checkbox"
            disabled={busy}
            checked={configuration.include_spontaneous}
            onChange={(e) => update({ include_spontaneous: e.target.checked })}
          />
          Include independent Acousmatic spontaneous probes
        </label>
        <button
          disabled={
            busy ||
            presetLoading ||
            !!presetError ||
            !configuration.exercises.length
          }
        >
          Preview campaign
        </button>
      </form>
      <small>
        Fart and spontaneous probes always use Direct Raw. Only proven
        pre-execution failures can retry; uncertain outcomes require
        reconciliation.
      </small>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {preview && (
        <section aria-label="Campaign preview" className="benchmark-detail">
          <h3>Frozen-plan preview</h3>
          <p>
            {preview.plan.subject_invocations} subject simulations ·{" "}
            {preview.plan.process_passes} process passes · at most{" "}
            {preview.plan.maximum_attempts} attempts · $0 provider spending
          </p>
          <small className="benchmark-hash">
            Plan SHA-256: {preview.sha256}
          </small>
          <details>
            <summary>Review exact requests, order and qualification</summary>
            <pre>{JSON.stringify(preview.plan, null, 2)}</pre>
          </details>
          {preview.reasons.map((reason) => (
            <p key={reason}>{reason}</p>
          ))}
          <button
            disabled={busy || !preview.runnable}
            onClick={() =>
              void perform(async (signal) => {
                const value = await benchmarkApi<Campaign>(
                  "/campaigns/freeze",
                  {
                    body: {
                      configuration: preview.plan.configuration,
                      expected: preview.sha256,
                      idempotency_key: previewKey.current,
                    },
                    signal,
                  },
                );
                if (!signal.aborted) {
                  setSelected(value.id);
                  setPreview(null);
                  setDetail(value);
                  setMessage(
                    "Campaign frozen. Start it explicitly when ready.",
                  );
                  setRevision((n) => n + 1);
                }
              })
            }
          >
            Freeze reviewed campaign
          </button>
        </section>
      )}
      <h2>Campaign runs</h2>
      {unavailable > 0 && (
        <p role="alert">
          {unavailable} journals are unavailable or failed integrity checks.
          They cannot dispatch work.
        </p>
      )}
      {!rows.length && <p>No current campaign receipts.</p>}
      <div
        className="benchmark-table-scroll"
        tabIndex={0}
        role="region"
        aria-label="Campaign runs"
      >
        <table>
          <thead>
            <tr>
              <th>Campaign</th>
              <th>State</th>
              <th>Trial counts</th>
              <th>Conditions</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <th scope="row">
                  <button
                    aria-expanded={selected === row.id}
                    onClick={() => {
                      setSelected(row.id);
                      setTrial(null);
                    }}
                  >
                    {row.id.slice(0, 12)}
                  </button>
                </th>
                <td>{label(row.status)}</td>
                <td>
                  {Object.entries(row.counts)
                    .map(([k, v]) => `${label(k)}: ${v}`)
                    .join(" · ")}
                </td>
                <td>{row.configuration.conditions.map(label).join(" · ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {detail?.id === selected && (
        <section className="benchmark-detail" aria-label="Campaign detail">
          <h3>
            {detail.id.slice(0, 12)} · {label(detail.status)}
          </h3>
          <p>
            Sealed synthetic evidence · no quality score. Closing this page
            leaves the server worker running. Pause and stop settle at the next
            pass boundary.
          </p>
          <div className="benchmark-actions">
            {detail.status === "frozen" && (
              <button
                disabled={busy}
                onClick={() => control(detail.id, "start")}
              >
                Start campaign
              </button>
            )}
            {detail.status === "paused" && (
              <button
                disabled={busy || detail.worker_active}
                onClick={() => control(detail.id, "resume")}
              >
                Resume campaign
              </button>
            )}
            {["running", "queued"].includes(detail.status) && (
              <button
                disabled={busy}
                onClick={() => control(detail.id, "pause")}
              >
                Pause campaign
              </button>
            )}
            {["frozen", "running", "queued", "paused", "pausing"].includes(
              detail.status,
            ) && (
              <button
                disabled={busy}
                onClick={() => control(detail.id, "stop")}
              >
                Stop campaign
              </button>
            )}
            {detail.status === "needs_review" && (
              <button
                disabled={busy}
                onClick={() => control(detail.id, "reconcile")}
              >
                Reconcile without redispatch
              </button>
            )}
          </div>
          <p className="benchmark-hash">Plan SHA-256: {detail.plan_sha256}</p>
          <div
            className="benchmark-table-scroll"
            tabIndex={0}
            role="region"
            aria-label="Campaign trials"
          >
            <table>
              <thead>
                <tr>
                  <th>Trial</th>
                  <th>Exercise / variant</th>
                  <th>Condition / repetition</th>
                  <th>State</th>
                  <th>Attempts / sealed passes</th>
                </tr>
              </thead>
              <tbody>
                {detail.trials?.map((t) => (
                  <tr key={t.id}>
                    <th scope="row">
                      <button
                        disabled={busy}
                        onClick={() =>
                          void perform(async (signal) => {
                            const value = await benchmarkApi(
                              `/campaigns/${detail.id}/trials/${t.id}`,
                              { signal },
                            );
                            if (!signal.aborted) setTrial(value);
                          })
                        }
                      >
                        {t.id.slice(0, 10)}
                      </button>
                    </th>
                    <td>
                      {label(t.exercise)} · {label(t.variant)}
                    </td>
                    <td>
                      {label(t.condition)} ·{" "}
                      {t.repetition === 0
                        ? "canonical"
                        : `robustness ${t.repetition}`}
                    </td>
                    <td>{label(t.status)}</td>
                    <td>
                      {t.attempts} / {t.sealed_passes}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {trial !== null && (
            <details open>
              <summary>Trial requests, attempts and sealed response</summary>
              <pre>{JSON.stringify(trial, null, 2)}</pre>
            </details>
          )}
        </section>
      )}
    </section>
  );
}
