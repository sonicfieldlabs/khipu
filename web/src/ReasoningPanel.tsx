import { RunRoles } from "./DirectRoles";
import { useLocalControls } from "./useLocalControls";
export type RelisteningStep = {
  id: string;
  route_preset: string;
  listening_mode?: string | null;
  model_id?: string | null;
  audio_model?: import("./khipuSettings").AudioModel | null;
  context_policy: "independent" | "informed";
  context_steps?: string[];
  focus?: string | null;
};

export type RelisteningSettings = {
  enabled: boolean;
  modalities: string[];
  steps?: RelisteningStep[];
};
import { useStackVisible } from "./useKhipuFeed";
import { usePrivateRead } from "./usePrivateRead";
import { useEffect, useState } from "react";
import { useKhipu } from "./KhipuContext";
import { scoped } from "./api";
import { Toggle } from "./Toggle";
import type { Attention, Boundaries } from "./AttentionControls";
import { modelRoutingUI } from "./features";
import { OrchestrationControls } from "./RoutingPanel";
import { Help, StatusChip } from "./ui";

export type SituatedSettings = {
  _revision?: string;
  enabled: boolean;
  provider_id: string;
  model_id: string | null;
  context: { sound: boolean; memories: boolean; web: boolean };
  attention: Attention;
  boundaries: Boundaries;
  relistening: RelisteningSettings;
  rules: {
    adaptive_analysis?: boolean;
    adaptive_windows?: boolean;
    acoustic_retrieval?: "off" | "related" | "contrast";
    review_generation?: boolean;
    autonomous: boolean;
    loop: boolean;
    relisten: "never" | "gaps" | "always";
    relisten_route: string;
    continuation: "never" | "relations" | "always";
    branch: boolean;
    generate: boolean;
    max_steps: number;
    max_relistens: number;
    max_branches: number;
    max_generations: number;
    generation_model: string;
    generation_seconds: number;
  };
};
type Model = { id: string; name: string };
export const reasoningApi = scoped(
  "/api/owner/reasoning/",
  "Reasoning is unavailable",
);
export function ReasoningPanel({ connected }: { connected: boolean }) {
  const visible = useStackVisible();
  const {
    options,
    reasoning: config,
    setReasoning: setConfig,
    hydrateReasoning,
    flushReasoning,
    syncStatus,
    dirtyReasoning,
    reloadReasoning,
    catalog,
  } = useKhipu();
  const [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false),
    [revision, setRevision] = useState(0);
  const [credential, setCredential] = useState("");
  const localControls = useLocalControls(connected);
  useEffect(() => {
    if (!connected || !visible) return;
    const c = new AbortController();
    reasoningApi("config", { signal: c.signal, limit: 131072 })
      .then((v) => {
        if (!c.signal.aborted) {
          hydrateReasoning(v);
          setError("");
        }
      })
      .catch((e) => !c.signal.aborted && setError(e.message));
    return () => c.abort();
  }, [connected, revision, visible]);
  const modelRead = usePrivateRead<{ models: Model[] }>({
    key: `reasoning:models:${config?.provider_id}:${revision}`,
    enabled: connected && !!config?.provider_id,
    load: (signal) =>
      reasoningApi(
        "models?provider_id=" + encodeURIComponent(config?.provider_id ?? ""),
        { signal },
      ),
  });
  const models = modelRead.value?.models ?? [];
  function patch(value: Partial<SituatedSettings>) {
    setConfig((c) => (c ? { ...c, ...value } : c));
    setNotice("");
  }
  async function save() {
    if (!config) return;
    setBusy(true);
    setError("");
    try {
      await flushReasoning();
      setNotice("Saved. Applies to new listening paths.");
      window.dispatchEvent(new Event("situated-settings-changed"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const provider = catalog.providers.find((p) => p.id === config?.provider_id);
  const acceptsCredential =
    provider &&
    ["google", "alibaba", "stepfun", "groq", "openrouter"].includes(
      provider.id,
    );
  if (!config)
    return (
      <div>
        <p>
          {connected
            ? "Loading situated listener…"
            : "Connect Oída to configure reasoning."}
        </p>
        {syncStatus && <p role="status">{syncStatus}</p>}
        {(error || modelRead.error) && (
          <p role="alert">{error || modelRead.error?.message}</p>
        )}
        <button
          onClick={() =>
            void reloadReasoning()
              .then(() => setRevision((v) => v + 1))
              .catch((e) => setError(e.message))
          }
        >
          Reload reasoning options
        </button>
      </div>
    );
  return (
    <div className="situated-settings">
      <RunRoles role="reasoning" />
      {options.reasoning_harness && (
        <p>
          Oída defaults below remain separate from the direct inquiry selected
          for runs.
        </p>
      )}
      <fieldset disabled={busy}>
        <div className="situated-contexts">
          <Toggle
            label="Reasoning"
            shared
            checked={config.enabled}
            onChange={(enabled) => patch({ enabled })}
          />
          {(
            [
              ["sound", "Sound evidence"],
              ["memories", "Memory"],
              ["web", "Web search"],
            ] as const
          ).map(([key, label]) => (
            <Toggle
              key={key}
              label={label}
              shared
              checked={config.context[key]}
              onChange={(value) =>
                patch({ context: { ...config.context, [key]: value } })
              }
            />
          ))}
        </div>
        <div className="situated-grid">
          <label>
            LLM provider <small className="shared-chip">Shared</small>
            <select
              value={config.provider_id}
              onChange={(e) =>
                patch({ provider_id: e.target.value, model_id: null })
              }
            >
              {catalog.providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.id === "local_structured"
                    ? "No LLM · local inspection"
                    : p.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Reasoning model <small className="shared-chip">Shared</small>
            <select
              value={config.model_id || ""}
              onChange={(e) => patch({ model_id: e.target.value || null })}
            >
              <option value="">Provider default</option>
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p className="source-detail">
          Next-move rules, attention and autonomy boundaries live in{" "}
          <a href="#routing">Routing</a>.
        </p>
        {provider && (
          <div className="source-detail provider-line">
            <span>
              {provider.detail} · {provider.locality}
            </span>
            {!provider.enabled && (
              <button
                disabled={!provider.available}
                onClick={async () => {
                  try {
                    const v = await reasoningApi("enable", {
                      body: { provider_id: provider.id },
                    });
                    catalog.setProviders(
                      v.providers.filter(
                        (p: { id: string }) => p.id !== "oida_moss",
                      ),
                    );
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                Enable {provider.name}
              </button>
            )}
          </div>
        )}
        {acceptsCredential && (
          <section
            className="situated-subsection"
            aria-labelledby="provider-key-title"
          >
            <h3 id="provider-key-title">Provider credential</h3>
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
                    value={credential}
                    autoComplete="off"
                    spellCheck={false}
                    onChange={(event) => setCredential(event.target.value)}
                  />
                </label>
                <button
                  disabled={!credential || busy}
                  onClick={async () => {
                    setBusy(true);
                    setError("");
                    try {
                      await reasoningApi(
                        "providers/" +
                          encodeURIComponent(provider.id) +
                          "/credential",
                        { method: "PUT", body: { credential } },
                      );
                      setCredential("");
                      setNotice(
                        "Credential saved. Provider enablement and an explicit audio probe are still required.",
                      );
                      setRevision((value) => value + 1);
                    } catch (failure) {
                      setError((failure as Error).message);
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  Save credential
                </button>
                <button
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    setError("");
                    try {
                      await reasoningApi(
                        "providers/" +
                          encodeURIComponent(provider.id) +
                          "/credential",
                        { method: "DELETE" },
                      );
                      setCredential("");
                      setNotice(
                        "Credential removed. Previous audio probes are no longer valid.",
                      );
                      setRevision((value) => value + 1);
                    } catch (failure) {
                      setError((failure as Error).message);
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  Remove credential
                </button>
              </div>
            )}
          </section>
        )}
        {!modelRoutingUI && <OrchestrationControls />}
      </fieldset>
      <div className="control-actions">
        <button
          onClick={save}
          disabled={busy || !!(config.enabled && !provider?.enabled)}
        >
          {busy ? "Saving…" : "Save now"}
        </button>
        <button
          disabled={busy}
          onClick={() =>
            void reloadReasoning().catch((e) => setError(e.message))
          }
        >
          Reload saved settings
        </button>
        <StatusChip tone="muted">
          {syncStatus || (dirtyReasoning ? "Unsaved changes" : "Saved ✓")}
        </StatusChip>
        <a href="/history#reasoning-paths">Reasoning paths in History ↗</a>
      </div>
      {config.enabled && provider && !provider.enabled && (
        <p className="action-reason">
          Enable the selected provider before saving with Reasoning on.
        </p>
      )}
      <Help summary="About situated reasoning">
        <p>
          A situated listener reads sonic events and finds relations and gaps;
          the next bounded move is admitted in <a href="#routing">Routing</a>.
          Each decision and action is retained in History. Settings autosave;
          Save now flushes immediately.
        </p>
        <p>
          The current event ID stays as the anchor. Sound adds listening-model
          evidence; Memory adds related Auditum records; Web adds search
          snippets. Contexts never modify the original record. Discovery also
          respects its sound-count limit and permitted search locations; Control
          uses its own generation strategy.
        </p>
        <p>
          Pause, redirect, fork and preserve memory landmarks from active
          attention paths in History. LISTENING.md is the listening identity;
          the covenant separately governs permissions and retention.
        </p>
      </Help>
      {(error || modelRead.error) && (
        <p role="alert">{error || modelRead.error?.message}</p>
      )}
      {notice && <p role="status">{notice}</p>}
    </div>
  );
}
