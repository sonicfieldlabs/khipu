import { StepRoles } from "./DirectRoles";
import { Providers } from "./HarnessControls";
import { readDraft, writeDraft } from "./draftStorage";
import { EcologyControls } from "./EcologyControls";
import { useEffect, useRef, useState } from "react";
import {
  AttentionControls,
  BoundaryControls,
  BudgetSummary,
  defaultAttention,
  defaultBoundaries,
} from "./AttentionControls";
import type { DiscoveryOptions } from "./DiscoveryPanel";
import {
  listeningModelPatch,
  type AudioModel,
  type Options,
} from "./khipuSettings";
import { sanitizeModulation } from "./modulation";
import { Toggle } from "./Toggle";
import { Help } from "./ui";
export function useSwarmSetup({
  options,
  catalog,
  loop,
  api,
  notice,
  fail,
  setBusy,
  launched,
  onEditModulation,
}: {
  catalog: {
    routes: { id: string; name: string }[];
    models: {
      id: string;
      name: string;
      available?: boolean;
      audio_model?: AudioModel;
    }[];
    modalities: string[];
    ready?: boolean;
  };
  options: Options;
  loop: () => any;
  api: (path: string, body?: object) => Promise<any>;
  notice: (s: string) => void;
  fail: (s: string) => void;
  setBusy: (v: boolean) => void;
  launched: (programs: any[]) => void;
  onEditModulation: (index: number) => void;
}) {
  const [agents, setAgents] = useState<any[]>(() => {
    try {
      const saved = JSON.parse(readDraft("telar-swarm-v1") || "[]");
      return Array.isArray(saved)
        ? saved
            .filter(
              (p) =>
                p &&
                typeof p.name === "string" &&
                Array.isArray(p.steps) &&
                p.limits &&
                Number.isFinite(p.limits.max_operations) &&
                Number.isFinite(p.limits.time_seconds) &&
                p.attention &&
                Number.isFinite(p.cycles),
            )
            .slice(0, 3)
            // A stored agent keeps its plan, but a modulation draft that has
            // outlived the schema is dropped rather than refused at Run.
            .map((p) => ({
              ...p,
              modulation: sanitizeModulation(p.modulation),
            }))
        : [];
    } catch {
      return [];
    }
  });
  useEffect(() => {
    try {
      writeDraft("telar-swarm-v1", JSON.stringify(agents));
    } catch {
      notice(
        "This browser could not retain the Swarm draft. Completed executions remain in History.",
      );
    }
  }, [agents]);
  const request = useRef<{ fingerprint: string; id: string } | null>(null);
  const count = useRef(agents.length);
  count.current = agents.length;
  function add(plan: any) {
    if (count.current >= 3) {
      fail(
        "Swarm supports up to three agents. Remove an agent before adding another.",
      );
      return;
    }
    setAgents((old) =>
      [
        ...old,
        {
          ...structuredClone(plan),
          name: `Agent ${old.length + 1} · ${plan.name}`.slice(0, 80),
          kind: "loop",
          attention: plan.attention || defaultAttention,
        },
      ].slice(0, 3),
    );
    notice(
      "Loop added to Swarm. Review its limits, then press Run with Swarm selected.",
    );
  }
  const addRef = useRef(add);
  addRef.current = add;
  useEffect(() => {
    const fork = (event: Event) =>
      addRef.current((event as CustomEvent).detail);
    window.addEventListener("swarm-fork", fork);
    return () => window.removeEventListener("swarm-fork", fork);
  }, []);
  function addDiscovery(discovery: DiscoveryOptions) {
    add({
      name: "Discovery",
      kind: "loop",
      steps: [],
      discovery,
      cycles: 3,
      limits: {
        ...defaultBoundaries,
        scope: discovery.web ? "discovery" : "library",
      },
      allow_generation: false,
    });
  }
  function patch(index: number, changes: any) {
    setAgents((old) =>
      old.map((p, i) => (i === index ? { ...p, ...changes } : p)),
    );
  }
  function patchModulation(index: number, modulation: any) {
    patch(index, { modulation });
  }
  async function startSwarm() {
    if (!agents.length) {
      fail("Add at least one loop in Signals → Swarm.");
      return;
    }
    setBusy(true);
    fail("");
    try {
      const fingerprint = JSON.stringify(agents);
      if (request.current?.fingerprint !== fingerprint)
        request.current = { fingerprint, id: crypto.randomUUID() };
      const result = await api("swarm", {
        request_id: request.current.id,
        name: "Listening Swarm",
        agents,
      });
      request.current = null;
      launched(result.agents);
      notice("Swarm started. Follow each agent in Monitoring.");
    } catch (e) {
      fail((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const swarmSection = (
    <article className="source-panel swarm-setup">
      <Providers />
      <div className="control-actions">
        <button
          disabled={agents.length >= 3 || catalog.ready === false}
          onClick={() =>
            add({
              name: options.source.label,
              steps: [options],
              cycles: 3,
              limits: defaultBoundaries,
              allow_generation: false,
            })
          }
        >
          Add Quick Setup loop
        </button>
        <button
          disabled={agents.length >= 3}
          onClick={() => {
            const value = loop();
            if (!value.steps.length) fail("Choose material in Loop first.");
            else add(value);
          }}
        >
          Add configured Loop
        </button>
        <button
          disabled={
            agents.length > 0 ||
            (!["library", "simulated"].includes(options.source.kind) &&
              !options.source.folder_sweep) ||
            !options.source.ref
          }
          title="Three perspectives on a Library sound or folder sweep: Field, Archive and Material"
          onClick={async () => {
            setBusy(true);
            fail("");
            try {
              const result = await api("recipes", options);
              setAgents(result.agents);
              notice(
                "Field, Archive and Material prepared. Review limits and generation permission before Run.",
              );
            } catch (e) {
              fail((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          Prepare three-role recipe
        </button>
        <a href="#discovery">Configure Discovery ↗</a>
      </div>
      <p className="budget-summary">
        {agents.length} / 3 agents · maximum{" "}
        {agents.reduce((n, a) => n + a.limits.max_operations, 0)} operations
        across the Swarm ·{" "}
        {agents.length
          ? Math.max(...agents.map((a) => a.limits.time_seconds)) / 60
          : 0}{" "}
        min longest window.
      </p>
      <div className="swarm-grid">
        {agents.map((agent, index) => (
          <section
            className="swarm-agent"
            key={index}
            aria-label={`Swarm agent ${index + 1}`}
          >
            <div className="section-heading">
              <h3>Agent {index + 1}</h3>
              <button
                aria-label={`Remove agent ${index + 1}`}
                onClick={() =>
                  setAgents((v) => v.filter((_, i) => i !== index))
                }
              >
                Remove
              </button>
            </div>
            <button
              className="swarm-modulation-link"
              onClick={() => onEditModulation(index)}
            >
              Modulation ·{" "}
              {agent.modulation?.enabled
                ? `${(agent.modulation.routes || []).length} route${
                    (agent.modulation.routes || []).length === 1 ? "" : "s"
                  }`
                : "off"}
            </button>
            <label>
              Agent name
              <input
                maxLength={80}
                value={agent.name}
                onChange={(e) => patch(index, { name: e.target.value })}
              />
            </label>
            <p>
              {agent.discovery
                ? `Discovery · ${agent.discovery.count} sounds per cycle · ${agent.discovery.memory ? "memory context" : "random / directed start"} · ${agent.discovery.web ? "web on" : "web off"}`
                : agent.steps
                    .map(
                      (s: Options) =>
                        `${s.source.label} · ${s.source.route_preset} · ${s.source.listening_mode || "default modality"}`,
                    )
                    .join(" → ")}
            </p>
            {agent.steps.map((step: Options, stepIndex: number) => {
              const update = (source: Partial<Options["source"]>) =>
                patch(index, {
                  steps: agent.steps.map((s: Options, i: number) =>
                    i === stepIndex
                      ? { ...s, source: { ...s.source, ...source } }
                      : s,
                  ),
                });
              return (
                <div key={stepIndex} className="agent-listening-controls">
                  <EcologyControls
                    value={step}
                    onChange={(value) =>
                      patch(index, {
                        steps: agent.steps.map((s: Options, i: number) =>
                          i === stepIndex ? value : s,
                        ),
                      })
                    }
                  />
                  {agent.steps.length > 1 && <h4>Step {stepIndex + 1}</h4>}
                  <StepRoles
                    options={step}
                    update={(value) =>
                      patch(index, {
                        steps: agent.steps.map((s: Options, i: number) =>
                          i === stepIndex ? value : s,
                        ),
                      })
                    }
                  />
                  <label>
                    Listening model
                    <select
                      value={
                        step.source.audio_model
                          ? (catalog.models.find(
                              (m) =>
                                m.audio_model?.deployment_id ===
                                step.source.audio_model?.deployment_id,
                            )?.id ?? "")
                          : step.source.model_id || ""
                      }
                      onChange={(e) => {
                        const val = e.target.value;
                        const found = catalog.models.find((m) => m.id === val);
                        update(
                          val
                            ? listeningModelPatch(found ?? { id: val })
                            : { model_id: null, audio_model: null },
                        );
                      }}
                    >
                      <option value="">Observation contract</option>
                      {catalog.models.map((m) => (
                        <option key={m.id} value={m.id} disabled={!m.available}>
                          {m.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Listening route
                    <select
                      value={step.source.route_preset}
                      onChange={(e) => update({ route_preset: e.target.value })}
                    >
                      {catalog.routes.map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Listening modality
                    <select
                      value={step.source.listening_mode || ""}
                      onChange={(e) =>
                        update({ listening_mode: e.target.value || null })
                      }
                    >
                      <option value="">Default modality</option>
                      {catalog.modalities.map((m) => (
                        <option key={m} value={m}>
                          {m}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              );
            })}
            <AttentionControls
              value={agent.attention}
              onChange={(attention) => patch(index, { attention })}
            />
            <label>
              Maximum cycles
              <input
                type="number"
                min={1}
                max={24}
                value={agent.cycles}
                onChange={(e) =>
                  patch(index, { cycles: Number(e.target.value) })
                }
              />
            </label>
            {agent.discovery && (
              <Toggle
                label="Automatic preview listening"
                checked={agent.discovery.auto_listen}
                onChange={(auto_listen) =>
                  patch(index, {
                    discovery: { ...agent.discovery, auto_listen },
                  })
                }
              />
            )}
            <Toggle
              label="Generation permission"
              checked={agent.allow_generation}
              onChange={(allow_generation) =>
                patch(index, { allow_generation })
              }
            />
            <details>
              <summary>Boundaries and source configuration</summary>
              <BoundaryControls
                value={agent.limits}
                onChange={(limits) => patch(index, { limits })}
              />
              <pre>
                {JSON.stringify(agent.discovery || agent.steps, null, 2)}
              </pre>
            </details>
            <BudgetSummary
              limits={agent.limits}
              cycles={agent.cycles}
              generate={agent.allow_generation}
            />
          </section>
        ))}
      </div>
      {!agents.length && (
        <p className="source-detail">
          No agents prepared. Choose a signal and model in Quick Setup, then add
          its loop here. Discovery can also send an exploration into this Swarm.
        </p>
      )}
      <Help summary="About Swarm">
        <p>
          Up to three listening loops run together with shared listening
          hardware; queued work waits while other agents reason or search. The
          three-role recipe starts from a Library sound or indexed folder sweep
          and shares its broad analysis: Field adds event hypotheses, Archive
          retrieves acoustic contrast, Material adds rhythm evidence and reviews
          a response when generation is enabled. Pause, redirect, fork and stop
          agents in Monitoring; completed records remain in History. Forking
          prepares another loop for review; it does not create unbounded agents.
        </p>
      </Help>
    </article>
  );
  return {
    startSwarm,
    addDiscovery,
    swarmSection,
    agents,
    setAgents,
    patchModulation,
  };
}
