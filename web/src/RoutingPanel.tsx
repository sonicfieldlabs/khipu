import { RunRoles } from "./DirectRoles";
import { usePrivateRead } from "./usePrivateRead";
import { useLocalControls } from "./useLocalControls";
import { useEffect, useState } from "react";
import { useKhipu } from "./KhipuContext";
import { useKhipuFeed, useStackVisible } from "./useKhipuFeed";
import { scoped } from "./api";
import {
  AttentionControls,
  BoundaryControls,
  defaultAttention,
  defaultBoundaries,
} from "./AttentionControls";
import {
  initialDecision,
  clampDuration,
  maximumDuration,
  minimumDuration,
} from "./khipuSettings";
import { GenerationModels } from "./GenerationModels";
import { CircuitGroup } from "./CircuitPanel";
import { Toggle } from "./Toggle";
import type { SituatedSettings } from "./ReasoningPanel";
import { permittedActions } from "./modelRoles";
import { Help, Reason, StatusChip } from "./ui";

const routingApi = scoped("/api/owner/routing/", "Routing is unavailable");
const reasoningApi = scoped(
  "/api/owner/reasoning/",
  "Reasoning is unavailable",
);

type RoutingJob = {
  id: string;
  agent: string;
  status: string;
  cancel_requested: boolean;
  queue_wait_ms: number;
  execution_ms: number | null;
  error?: string;
};
type RoutingCostState = {
  revision: string;
  committed_usd: number;
  unpriced_attempts: number;
  config: { workspace_ceiling_usd: number | null; prices: unknown[] };
};

function RoutingActivity({ localControls }: { localControls: boolean }) {
  const visible = useStackVisible();
  const [revision, setRevision] = useState(0);
  const [ceiling, setCeiling] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const retained = usePrivateRead<{
    jobs: RoutingJob[];
    costs: RoutingCostState;
  }>({
    key: `routing:activity:${revision}`,
    enabled: visible,
    interval: 5000,
    load: async (signal) => {
      const [queue, cost] = await Promise.all([
        routingApi("queue", { signal }),
        routingApi("costs", { signal }),
      ]);
      return { jobs: queue.jobs ?? [], costs: cost as RoutingCostState };
    },
  });
  const jobs = retained.value?.jobs ?? [];
  const costs = retained.value?.costs ?? null;
  async function cancel(id: string) {
    setBusy(true);
    try {
      await routingApi(`jobs/${encodeURIComponent(id)}/cancel`, {
        method: "POST",
      });
      setRevision((v) => v + 1);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function saveCeiling() {
    if (!costs || !localControls) return;
    const amount = ceiling.trim() ? Number(ceiling) : null;
    if (amount !== null && (!Number.isFinite(amount) || amount < 0)) {
      setError("Enter a nonnegative dollar amount.");
      return;
    }
    setBusy(true);
    try {
      await routingApi("costs/config", {
        method: "POST",
        body: {
          ...costs.config,
          workspace_ceiling_usd: amount,
          expected_revision: costs.revision,
        },
      });
      setRevision((v) => v + 1);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      aria-label="Routing queue and budget"
      className="situated-subsection"
    >
      <h3>Queue and budget</h3>
      {!localControls && (
        <p className="source-detail">
          Spending limits can be changed only from Khipu on this computer.
        </p>
      )}
      {(error || retained.error) && (
        <p role="alert">{error || retained.error?.message}</p>
      )}
      {costs && (
        <>
          <p>
            ${costs.committed_usd.toFixed(4)} reserved or accounted for ·{" "}
            {costs.unpriced_attempts} attempts awaiting a price or billing
            receipt.
          </p>
          <p>
            Workspace ceiling:{" "}
            {costs.config.workspace_ceiling_usd === null
              ? "None set"
              : `$${costs.config.workspace_ceiling_usd.toFixed(2)}`}
            . Model calls under a ceiling require a verified provider price
            basis.
          </p>
          <label>
            New workspace ceiling (USD; blank removes it)
            <input
              type="number"
              min="0"
              step="0.01"
              disabled={!localControls || busy}
              value={ceiling}
              onChange={(e) => setCeiling(e.target.value)}
            />
          </label>
          <button
            disabled={busy || !localControls}
            onClick={() => void saveCeiling()}
          >
            Save ceiling
          </button>
        </>
      )}
      {jobs.length === 0 ? (
        <p>No routing jobs to show.</p>
      ) : (
        <ul>
          {jobs.slice(0, 12).map((job) => (
            <li key={job.id}>
              <span>
                {job.agent} · {job.status}
                {job.cancel_requested ? " · cancellation requested" : ""} ·
                waited {Math.max(0, job.queue_wait_ms)} ms
              </span>
              {job.execution_ms !== null && (
                <span> · processing {job.execution_ms} ms</span>
              )}
              {job.error && <small>{job.error}</small>}
              {["queued", "running"].includes(job.status) && (
                <button
                  disabled={busy || job.cancel_requested}
                  onClick={() => void cancel(job.id)}
                >
                  Cancel {job.agent} decision
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/**
 * The bounded next-move rules, attention and autonomy boundaries. These are
 * the orchestration controls (plan §5.2): Routing renders them; the Reasoning
 * panel renders the same block whenever the model-routing UI flag is off, so
 * the rollback switch cannot strand a setting.
 */
export function OrchestrationControls() {
  const {
    reasoning: config,
    setReasoning: setConfig,
    flushReasoning,
    catalog,
    syncStatus,
    dirtyReasoning,
  } = useKhipu();
  const [busy, setBusy] = useState(false);
  if (!config) return null;
  const generatorRange = catalog.generators.find(
    (g) => g.id === config.rules.generation_model,
  );
  function rule(value: Partial<SituatedSettings["rules"]>) {
    setConfig((c) => (c ? { ...c, rules: { ...c.rules, ...value } } : c));
  }
  async function save() {
    setBusy(true);
    try {
      await flushReasoning();
      window.dispatchEvent(new Event("situated-settings-changed"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <section
        className="situated-subsection"
        aria-labelledby="routing-next-move-title"
      >
        <h3 id="routing-next-move-title" className="sr-only">
          Next listening move
        </h3>
        <div className="situated-grid">
          <Toggle
            label="Execute next moves"
            detail="With Loop off, at most one next move executes"
            checked={config.rules.autonomous}
            onChange={(autonomous) => rule({ autonomous })}
          />
          <Toggle
            label="Loop"
            checked={config.rules.loop}
            onChange={(loop) => rule({ loop })}
          />
          <Toggle
            label="Planner selects specialists"
            checked={config.rules.adaptive_analysis ?? false}
            onChange={(adaptive_analysis) => rule({ adaptive_analysis })}
          />
          <Toggle
            label="Planner selects intervals within retained audio"
            checked={config.rules.adaptive_windows ?? false}
            onChange={(adaptive_windows) => rule({ adaptive_windows })}
          />
          <label>
            Re-listening condition
            <select
              value={config.rules.relisten}
              onChange={(e) =>
                rule({
                  relisten: e.target
                    .value as SituatedSettings["rules"]["relisten"],
                })
              }
            >
              <option value="never">Never</option>
              <option value="gaps">When evidence has gaps</option>
              <option value="always">Whenever useful</option>
            </select>
          </label>
          <label>
            New listening modality
            <select
              value={config.rules.relisten_route}
              onChange={(e) => rule({ relisten_route: e.target.value })}
            >
              {catalog.routes.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Continue to another sound
            <select
              value={config.rules.continuation}
              onChange={(e) =>
                rule({
                  continuation: e.target
                    .value as SituatedSettings["rules"]["continuation"],
                })
              }
            >
              <option value="never">Never</option>
              <option value="relations">When a relation is found</option>
              <option value="always">Whenever useful</option>
            </select>
          </label>
          <label>
            Acoustic route in autonomous paths
            <select
              value={config.rules.acoustic_retrieval || "off"}
              onChange={(e) =>
                rule({
                  acoustic_retrieval: e.target.value as
                    "off" | "related" | "contrast",
                })
              }
            >
              <option value="off">Off</option>
              <option value="related">Related sounds</option>
              <option value="contrast">Contrast within retrieved sounds</option>
            </select>
          </label>
          <Toggle
            label="Branch in Discovery"
            checked={config.rules.branch}
            onChange={(branch) => rule({ branch })}
          />
          <Toggle
            label="Allow generation"
            checked={config.rules.generate}
            onChange={(generate) => rule({ generate })}
          />
          <Toggle
            label="Review a generated response before stopping"
            checked={!!config.rules.review_generation}
            onChange={(review_generation) => rule({ review_generation })}
          />
        </div>
        <div className="situated-grid situated-limits">
          {(
            [
              ["max_steps", "Reasoning cycle limit", 1, 12],
              ["max_relistens", "Re-listening limit", 0, 4],
              ["max_branches", "Branch limit", 0, 5],
              ["max_generations", "Generation limit", 0, 3],
            ] as const
          ).map(([key, label, min, max]) => (
            <label key={key}>
              {label}
              <input
                type="number"
                min={min}
                max={max}
                value={config.rules[key]}
                onChange={(e) => rule({ [key]: Number(e.target.value) })}
              />
            </label>
          ))}
          {config.rules.generate && (
            <>
              <label>
                Generation model
                <select
                  value={config.rules.generation_model}
                  onChange={(e) =>
                    rule({
                      generation_model: e.target.value,
                      generation_seconds: clampDuration(
                        e.target.value,
                        config.rules.generation_seconds,
                        catalog.generators.find((g) => g.id === e.target.value),
                      ),
                    })
                  }
                >
                  <GenerationModels />
                </select>
              </label>
              <label>
                Generated duration (seconds)
                <input
                  type="number"
                  min={minimumDuration(
                    config.rules.generation_model,
                    generatorRange,
                  )}
                  max={maximumDuration(
                    config.rules.generation_model,
                    generatorRange,
                  )}
                  value={config.rules.generation_seconds}
                  onChange={(e) =>
                    rule({ generation_seconds: Number(e.target.value) })
                  }
                />
              </label>
            </>
          )}
        </div>
      </section>
      <section
        className="situated-subsection"
        aria-labelledby="routing-attention-title"
      >
        <h3 id="routing-attention-title">Direction of attention</h3>
        <AttentionControls
          value={config.attention || defaultAttention}
          onChange={(attention) =>
            setConfig((c) => (c ? { ...c, attention } : c))
          }
        />
      </section>
      <section
        className="situated-subsection"
        aria-labelledby="routing-autonomy-title"
      >
        <h3 id="routing-autonomy-title">Autonomy boundaries</h3>
        <BoundaryControls
          value={config.boundaries || defaultBoundaries}
          onChange={(boundaries) =>
            setConfig((c) => (c ? { ...c, boundaries } : c))
          }
        />
      </section>
      <div className="control-actions">
        <button disabled={busy} onClick={() => void save()}>
          Save routing settings
        </button>
        <StatusChip tone="muted">
          {syncStatus || (dirtyReasoning ? "Unsaved changes" : "Saved ✓")}
        </StatusChip>
      </div>
      <PermittedActions config={config} />
      <LastAdmittedDecision />
      <Help summary="About decision routing">
        <p>
          Decision routing chooses the next bounded action and its configuration
          between listening, reasoning and sounding. The owner queues decisions
          by agent, and the autonomy boundaries admit each move. Jev and local
          decision models use these same limits.
        </p>
        <p>
          Every decision is a proposal: the same admission path validates
          manual, rules-based and model-proposed moves, and model confidence
          never grants access or increases a budget. Last admitted decisions
          stay inspectable in History.
        </p>
      </Help>
    </>
  );
}

function PermittedActions({ config }: { config: SituatedSettings | null }) {
  const chips = permittedActions(config);
  if (!chips.length) return null;
  return (
    <ul className="action-chips" aria-label="Permitted actions">
      {chips.map((chip) => (
        <li key={chip.label}>
          <StatusChip active={chip.on} tone={chip.on ? undefined : "muted"}>
            {chip.label}
          </StatusChip>
        </li>
      ))}
    </ul>
  );
}

export function LastAdmittedDecision() {
  const feed = useKhipuFeed();
  const decision = feed.data?.latest_admitted_decision as
    | { chain_id: string; action: string; summary: string; timestamp: string }
    | undefined;
  if (!decision) return null;
  return (
    <p className="source-detail">
      Last admitted decision in this view:{" "}
      <strong>{decision.action ?? "stop"}</strong> ·{" "}
      {decision.summary.slice(0, 200)}{" "}
      <a href={`/history?execution=attention:${decision.chain_id}`}>
        inspect ↗
      </a>
    </p>
  );
}

/** Stack → Routing (plan §5.2): the decision/routing section. */
export function RoutingPanel({ connected }: { connected: boolean }) {
  const visible = useStackVisible();
  const {
    reasoning: config,
    options,
    setOptions,
    syncStatus,
    catalog,
    hydrateDecision,
    hydrateReasoning,
    decisionLoaded,
  } = useKhipu();
  const providers: DecisionProviderRow[] =
    catalog.modelFederation?.catalogs?.routing?.providers ?? [];
  const [savedRevision, setSavedRevision] = useState<string | undefined>(
    undefined,
  );
  const saved: SavedRouting | null = decisionLoaded
    ? {
        ...options.decision,
        _revision: savedRevision ?? options.decision.revision ?? undefined,
      }
    : null;
  const setSaved = (value: SavedRouting | null) => {
    if (!value) return;
    setOptions((current) => ({
      ...current,
      decision: {
        ...current.decision,
        ...value,
        contract: initialDecision.contract,
        allowed_actions:
          value.allowed_actions as typeof initialDecision.allowed_actions,
        limits: { ...initialDecision.limits, ...value.limits },
        enabled: current.decision.enabled,
      },
    }));
  };
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const qualificationRead = usePrivateRead<{ status: string }>({
    key: `routing:qualification:${revision}`,
    enabled: connected,
    interval: 5000,
    load: (signal) => routingApi("qualify/typesafe", { signal }),
  });
  const qualificationState = qualificationRead.value?.status ?? "";
  const [credential, setCredential] = useState("");
  const localControls = useLocalControls(connected);
  useEffect(() => {
    if (!connected || !visible || revision === 0) return;
    const controller = new AbortController();
    routingApi("config", { signal: controller.signal })
      .then((config) => {
        if (controller.signal.aborted) return;
        setSavedRevision(config._revision);
        hydrateDecision({
          ...initialDecision,
          ...config,
          revision: config._revision ?? null,
        });
        setError("");
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [connected, revision, hydrateDecision, visible]);
  // Routing reads the situated settings too. When it is the first view opened, nothing else has
  // loaded them, so it does (hydration keeps any edit not yet saved).
  useEffect(() => {
    if (!connected || !visible || config) return;
    const controller = new AbortController();
    reasoningApi("config", { signal: controller.signal, limit: 131072 })
      .then((value) => {
        if (!controller.signal.aborted) hydrateReasoning(value);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError((e as Error).message);
      });
    return () => controller.abort();
  }, [connected, visible, config, hydrateReasoning]);
  if (!connected || !config)
    return (
      <p className="unavailable">
        {error
          ? error
          : connected
            ? "Loading routing settings…"
            : "Connect Oída to configure routing."}
      </p>
    );
  async function saveRouting(patch: Record<string, unknown>) {
    if (!saved) return;
    const submitted = JSON.stringify(options.decision);
    if (
      saved.fallback === "provider" &&
      saved.fallback_provider_id === draftProvider
    ) {
      setError("Choose a fallback different from the selected router.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const value = await routingApi("config", {
        method: "POST",
        body: {
          ...saved,
          provider_id: draftProvider,
          model_id: draftModel,
          ...patch,
          _revision: saved._revision,
        },
      });
      setSavedRevision(value._revision);
      setOptions((o) =>
        JSON.stringify(o.decision) !== submitted
          ? {
              ...o,
              decision: { ...o.decision, revision: value._revision ?? null },
            }
          : {
              ...o,
              decision: {
                ...initialDecision,
                ...value,
                contract: initialDecision.contract,
                enabled: !!o.decision?.enabled,
                provider_id: value.provider_id || "rules",
                revision: value._revision ?? null,
              },
            },
      );
      setNotice("Routing settings saved on this Mac.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const draftProvider = options.decision.provider_id ?? "rules";
  const draftModel = options.decision.model_id;
  const eligibleFallbacks = providers.filter(
    (provider) => provider.available && provider.id !== draftProvider,
  );
  const routingModels = (providerId: string) =>
    providerId === "typesafe"
      ? [{ id: "jev-1.13.0", label: "Jev 1.13 · pinned", available: true }]
      : (catalog.modelFederation?.rows ?? [])
          .filter(
            (row) =>
              row.owner === "oida" &&
              row.kind === "model" &&
              row.provider_id === providerId &&
              row.roles.includes("reasoning") &&
              row.capabilities?.includes("text"),
          )
          .map((row) => ({
            id: row.model_id ?? row.id,
            label: row.label,
            available: row.available,
          }));
  return (
    <div className="routing-settings">
      <section
        className="situated-subsection"
        aria-labelledby="routing-core-title"
      >
        <h3 id="routing-core-title">Decision routing</h3>
        <RunRoles role="decision" />
        {!options.decision_harness && (
          <>
            <p id="routing-core-detail" className="source-detail">
              Chooses the text/API router used for run-level decisions (such as
              TypeSafe). Local audio-route decisions (Qwen-Audio-3.1-Jev-Tiny)
              live in <a href="/connections">Connections</a>.
            </p>
            <div className="situated-grid">
              <label>
                Router <small className="shared-chip">Shared</small>
                <select
                  value={draftProvider}
                  disabled={!saved || busy}
                  aria-describedby="routing-core-detail"
                  onChange={(event) => {
                    const provider = event.target.value;
                    const model = provider === "typesafe" ? "jev-1.13.0" : null;
                    setOptions((current) => ({
                      ...current,
                      decision: {
                        ...current.decision,
                        provider_id: provider,
                        model_id: model,
                      },
                    }));
                    setSaved(
                      saved && {
                        ...saved,
                        provider_id: provider,
                        model_id: model,
                        fallback:
                          saved.fallback_provider_id === provider
                            ? "stop"
                            : saved.fallback,
                        fallback_provider_id:
                          saved.fallback_provider_id === provider
                            ? null
                            : saved.fallback_provider_id,
                        fallback_model_id:
                          saved.fallback_provider_id === provider
                            ? null
                            : saved.fallback_model_id,
                      },
                    );
                  }}
                >
                  {providers.map((p) => (
                    <option
                      key={p.id}
                      value={p.id}
                      disabled={!p.available}
                      title={p.detail}
                    >
                      {p.name}
                      {!p.available ? " · unavailable" : ""}
                    </option>
                  ))}
                </select>
              </label>
              {draftProvider !== "rules" && (
                <label>
                  Decision model
                  <select
                    value={draftModel ?? ""}
                    disabled={!saved || busy}
                    onChange={(event) => {
                      const model = event.target.value || null;
                      setOptions((current) => ({
                        ...current,
                        decision: { ...current.decision, model_id: model },
                      }));
                      setSaved(saved && { ...saved, model_id: model });
                    }}
                  >
                    <option value="">Provider default</option>
                    {routingModels(draftProvider).map((model) => (
                      <option
                        key={model.id}
                        value={model.id}
                        disabled={!model.available}
                      >
                        {model.label}
                        {!model.available ? " · unavailable" : ""}
                      </option>
                    ))}
                    {draftModel &&
                      !routingModels(draftProvider).some(
                        (model) => model.id === draftModel,
                      ) && (
                        <option value={draftModel} disabled>
                          {draftModel} · unavailable
                        </option>
                      )}
                  </select>
                </label>
              )}
              <label>
                Fallback
                <select
                  value={saved?.fallback ?? "stop"}
                  disabled={!saved || busy}
                  onChange={(event) =>
                    setSaved(
                      saved && {
                        ...saved,
                        fallback: event.target
                          .value as SavedRouting["fallback"],
                        fallback_provider_id:
                          event.target.value === "provider"
                            ? (eligibleFallbacks[0]?.id ?? null)
                            : null,
                        fallback_model_id:
                          event.target.value === "provider" &&
                          eligibleFallbacks[0]?.id === "typesafe"
                            ? "jev-1.13.0"
                            : null,
                      },
                    )
                  }
                >
                  <option value="stop">Stop when the router fails</option>
                  <option value="provider" disabled={!eligibleFallbacks.length}>
                    Fall back to a named provider
                  </option>
                </select>
              </label>
              {saved?.fallback === "provider" && (
                <label>
                  Fallback provider
                  <select
                    value={saved.fallback_provider_id ?? ""}
                    disabled={busy}
                    onChange={(event) =>
                      setSaved({
                        ...saved,
                        fallback_provider_id: event.target.value,
                        fallback_model_id:
                          event.target.value === "typesafe"
                            ? "jev-1.13.0"
                            : null,
                      })
                    }
                  >
                    {eligibleFallbacks.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {saved?.fallback === "provider" &&
                !!saved.fallback_provider_id &&
                saved.fallback_provider_id !== "rules" && (
                  <label>
                    Fallback model
                    <select
                      value={saved.fallback_model_id ?? ""}
                      disabled={busy}
                      onChange={(event) =>
                        setSaved({
                          ...saved,
                          fallback_model_id: event.target.value || null,
                        })
                      }
                    >
                      <option value="">Provider default</option>
                      {routingModels(saved.fallback_provider_id ?? "rules").map(
                        (model) => (
                          <option
                            key={model.id}
                            value={model.id}
                            disabled={!model.available}
                          >
                            {model.label}
                            {!model.available ? " · unavailable" : ""}
                          </option>
                        ),
                      )}
                    </select>
                  </label>
                )}
            </div>
            <Toggle
              label="Permit listening text to reach an external router"
              detail="Audio permission alone is not text permission (§7.3)"
              checked={!!saved?.allow_external_text}
              disabled={!saved || busy}
              onChange={(value) =>
                setSaved(saved && { ...saved, allow_external_text: value })
              }
            />
            <div className="situated-grid">
              <label>
                Decision deadline (seconds)
                <input
                  type="number"
                  min="5"
                  max="900"
                  value={saved?.limits?.deadline_seconds ?? 120}
                  disabled={!saved || busy}
                  onChange={(event) =>
                    setSaved(
                      saved && {
                        ...saved,
                        limits: {
                          ...saved.limits,
                          deadline_seconds: Number(event.target.value) || 120,
                        },
                      },
                    )
                  }
                />
              </label>
              <label>
                Routing budget per run or swarm (USD; blank is unset)
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={saved?.limits?.max_cost_usd ?? ""}
                  disabled={!saved || busy}
                  onChange={(event) =>
                    setSaved(
                      saved && {
                        ...saved,
                        limits: {
                          ...saved.limits,
                          max_cost_usd:
                            event.target.value === ""
                              ? null
                              : Number(event.target.value),
                        },
                      },
                    )
                  }
                />
              </label>
            </div>
            <div className="control-actions">
              <button
                disabled={!saved || busy}
                onClick={() => void saveRouting({})}
              >
                {busy ? "Saving…" : "Save routing settings"}
              </button>
              <StatusChip tone={saved ? undefined : "muted"}>
                {saved
                  ? "Shared draft · defaults loaded"
                  : "Reading saved settings…"}
              </StatusChip>
              <button
                disabled={busy}
                onClick={() => {
                  setBusy(true);
                  void routingApi("config")
                    .then((value) => {
                      setSavedRevision(value._revision);
                      hydrateDecision(
                        {
                          ...initialDecision,
                          ...value,
                          revision: value._revision ?? null,
                        },
                        true,
                      );
                      setError("");
                    })
                    .catch((cause) => setError((cause as Error).message))
                    .finally(() => setBusy(false));
                }}
              >
                Reload saved routing settings
              </button>
            </div>
            {!saved && (
              <Reason>
                The saved routing configuration answers when the owner is
                connected; the browser never holds a provider key.
              </Reason>
            )}
            <Toggle
              label="Use decision routing in new runs"
              shared
              detail="Each run carries its own snapshot of these settings"
              checked={!!options.decision?.enabled}
              disabled={!saved}
              onChange={(value) =>
                setOptions((o) => ({
                  ...o,
                  decision: { ...o.decision, enabled: value },
                }))
              }
            />
          </>
        )}{" "}
      </section>
      <CircuitGroup connected={connected} />
      <TypeSafeCredential
        localControls={localControls}
        configured={
          providers.find((p) => p.id === "typesafe")?.credential_configured
        }
        busy={busy}
        onSaved={() => {
          setCredential("");
          setNotice(
            "Credential saved. Run the synthetic Jev protocol check before selecting it for routing.",
          );
          setRevision((value) => value + 1);
          catalog.refresh();
        }}
        onDeleted={() => {
          setCredential("");
          setNotice("Credential removed. Previous probes are no longer valid.");
          setRevision((value) => value + 1);
          catalog.refresh();
        }}
        onError={setError}
        value={credential}
        setValue={setCredential}
      />
      <div className="control-actions">
        <button
          disabled={
            busy ||
            !localControls ||
            qualificationState === "checking" ||
            !providers.find((provider) => provider.id === "typesafe")
              ?.credential_configured
          }
          onClick={() => {
            if (!localControls) return;
            setBusy(true);
            setError("");
            setNotice("");
            void routingApi("qualify/typesafe", {
              method: "POST",
              timeout: 60000,
            })
              .then(() => {
                setNotice(
                  "Jev passed synthetic protocol checks for the current credential. Audio-domain routing accuracy remains unqualified.",
                );
                catalog.refresh();
              })
              .catch((cause) => setError((cause as Error).message))
              .finally(() => {
                setBusy(false);
                setRevision((value) => value + 1);
              });
          }}
        >
          Check Jev protocol
        </button>
        <small>
          Explicit external request using synthetic text only; no Auditum record
          is sent. Provider charges may apply.
        </small>
      </div>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {syncStatus && <p role="status">{syncStatus}</p>}
      <OrchestrationControls />
      {!localControls && (
        <p className="source-detail">
          Protocol qualification makes provider calls and is available only on
          this computer.
        </p>
      )}
      <RoutingActivity localControls={localControls} />
    </div>
  );
}

type DecisionProviderRow = {
  id: string;
  name: string;
  kind: string;
  available: boolean;
  locality: string;
  detail?: string;
  credential_configured?: boolean | null;
};

type SavedRouting = {
  contract: string;
  enabled: boolean;
  provider_id: string | null;
  model_id: string | null;
  allowed_actions: string[];
  fallback: "stop" | "provider";
  fallback_provider_id: string | null;
  fallback_model_id: string | null;
  allow_external_text: boolean;
  limits: Record<string, number | null>;
  _revision?: string;
};

/** The TypeSafe credential lives in Oída's secret store, never in the browser. */
function TypeSafeCredential({
  localControls,
  configured,
  busy,
  onSaved,
  onDeleted,
  onError,
  value,
  setValue,
}: {
  localControls: boolean;
  configured?: boolean | null;
  busy: boolean;
  onSaved: () => void;
  onDeleted: () => void;
  onError: (message: string) => void;
  value: string;
  setValue: (value: string) => void;
}) {
  const [saving, setSaving] = useState(false);
  const locked = busy || saving;
  return (
    <section
      className="situated-subsection"
      aria-labelledby="typesafe-key-title"
    >
      <h3 id="typesafe-key-title">TypeSafe credential</h3>
      <p className="source-detail">
        Status: {configured ? "configured ✓" : "not configured"}. Stored in the
        Mac's keychain and referenced by the owner; the browser never holds it.
      </p>
      {!localControls ? (
        <p className="source-detail">
          Credentials can be changed only from Khipu on this computer.
        </p>
      ) : (
        <div className="provider-line">
          <label>
            API key
            <input
              type="password"
              value={value}
              disabled={locked}
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => setValue(event.target.value)}
            />
          </label>
          <button
            disabled={!value || locked}
            onClick={async () => {
              if (locked) return;
              setSaving(true);
              try {
                await reasoningApi("providers/typesafe/credential", {
                  method: "PUT",
                  body: { credential: value },
                });
                onSaved();
              } catch (failure) {
                onError((failure as Error).message);
              } finally {
                setSaving(false);
              }
            }}
          >
            Save credential
          </button>
          <button
            disabled={locked}
            onClick={async () => {
              if (locked) return;
              setSaving(true);
              try {
                await reasoningApi("providers/typesafe/credential", {
                  method: "DELETE",
                });
                onDeleted();
              } catch (failure) {
                onError((failure as Error).message);
              } finally {
                setSaving(false);
              }
            }}
          >
            Remove credential
          </button>
        </div>
      )}
    </section>
  );
}
