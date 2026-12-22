import { StepRoles } from "./DirectRoles";
import { directRoles } from "./harness";
import { Providers } from "./HarnessControls";
import { CircuitReadinessView } from "./CircuitPanel";
import { openStackSection, stackPath } from "./stackSections";
import { readDraft, writeDraft } from "./draftStorage";
import { readWindow, withWindowRoute } from "./windowMode";
import { WindowModeControl, type WindowMode } from "./WindowModeControl";
import { useKhipuFeed, refreshKhipuFeed } from "./useKhipuFeed";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTransientNotice } from "./useTransientNotice";
import type { Options, Preset } from "./RunWorkspace";
import {
  AttentionControls,
  BoundaryControls,
  BudgetSummary,
  defaultAttention,
  defaultBoundaries,
  type Boundaries,
} from "./AttentionControls";
import { useSwarmSetup } from "./SwarmSetup";
import { Toggle } from "./Toggle";
import { scoped } from "./api";
import { Help, StatusChip } from "./ui";
import { emptyModulation, sanitizeModulation } from "./modulation";
import type { ModulationPlan } from "./modulation";

type Node = { id: string; options: Options };

export type ProgramPlan = {
  kind: string;
  name: string;
  steps: Options[];
  cycles?: number;
  limits: Boundaries;
  allow_generation: boolean;
  window?: WindowMode;
  modulation?: ModulationPlan | null;
  parent_id?: string | null;
};

type ProgramPreset = {
  id: string;
  plan: ProgramPlan;
};

type ProgramRun = {
  id: string;
  status: string;
  cycle?: number;
  step?: number;
  waiting_for?: string | null;
  stopping_reason?: string | null;
  budget?: { operations_used?: number };
  plan: ProgramPlan;
};

export function isProgramPlan(value: unknown): value is ProgramPlan {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    Array.isArray(candidate.steps) &&
    Boolean(candidate.limits) &&
    typeof candidate.name === "string"
  );
}

const active = (p: Pick<ProgramRun, "status">) =>
  ["running", "paused", "pausing", "stopping"].includes(p.status);
const api = scoped("/api/owner/programs/", "Chain operation unavailable");

/** The loop's saved modulation draft; malformed storage falls back to off. */
function storedModulation(): ModulationPlan {
  try {
    return (
      sanitizeModulation(
        JSON.parse(readDraft("telar-loop-modulation-v1") || "null"),
      ) ?? emptyModulation()
    );
  } catch {
    /* a corrupt draft is simply discarded */
  }
  return emptyModulation();
}
export function useControlPrograms(
  options: Options,
  runPresets: Preset[],
  load: (options: Options) => void,
  catalog: {
    routes: { id: string; name: string }[];
    models: { id: string; name: string; available?: boolean }[];
    modalities: string[];
    ready?: boolean;
  },
  onEditAgentModulation: (index: number) => void = () => {},
) {
  const feed = useKhipuFeed();
  const [nodes, setNodes] = useState<Node[]>(() => {
      try {
        const v = JSON.parse(readDraft("telar-chain-v1") || "[]");
        return Array.isArray(v) ? v.slice(0, 24) : [];
      } catch {
        return [];
      }
    }),
    [name, setName] = useState("Current chain"),
    [started, setStarted] = useState<ProgramRun[]>([]),
    [savedPresets, setSavedPresets] = useState<ProgramPreset[]>([]),
    [target, setTarget] = useState("current_chain"),
    [cycles, setCycles] = useState(3),
    [limits, setLimits] = useState(defaultBoundaries),
    [generate, setGenerate] = useState(false),
    [attention, setAttention] = useState(defaultAttention),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useTransientNotice(),
    [parent, setParent] = useState<string | null>(null);
  const dragged = useRef<string | null>(null),
    request = useRef<{ fingerprint: string; id: string } | null>(null);
  useEffect(() => {
    try {
      writeDraft("telar-chain-v1", JSON.stringify(nodes));
    } catch {
      setNotice(
        "Current chain could not be cached in this browser. Save a chain preset to retain it on the Mac.",
      );
    }
  }, [nodes]);
  const [windowMode, setWindowMode] = useState<WindowMode | undefined>(() => {
    try {
      return readWindow(
        JSON.parse(readDraft("telar-loop-window-v1") || "null"),
      );
    } catch {
      return undefined;
    }
  });
  useEffect(() => {
    try {
      writeDraft("telar-loop-window-v1", JSON.stringify(windowMode ?? null));
    } catch {
      /* Saved presets remain available. */
    }
  }, [windowMode]);
  const [modulation, setModulation] =
    useState<ModulationPlan>(storedModulation);
  useEffect(() => {
    try {
      writeDraft("telar-loop-modulation-v1", JSON.stringify(modulation));
    } catch {
      /* the draft stays in memory; presets still save it on the Mac */
    }
  }, [modulation]);
  const connectionError = feed.error;
  const presets = useMemo<ProgramPreset[]>(() => {
    const listed: ProgramPreset[] = feed.data?.program_state?.presets ?? [];
    return [
      ...savedPresets.filter((p) => !listed.some((v) => v.id === p.id)),
      ...listed,
    ];
  }, [feed.data, savedPresets]);
  const programs = useMemo<ProgramRun[]>(() => {
    const listed: ProgramRun[] = feed.data?.program_state?.programs ?? [];
    return [
      ...started.filter((p) => !listed.some((v) => v.id === p.id)),
      ...listed,
    ];
  }, [feed.data, started]);
  const running = programs.find(active);
  function send() {
    if (nodes.length >= 24) {
      setError("A chain can contain up to 24 runs.");
      return;
    }
    setNodes((n) => [
      ...n,
      { id: crypto.randomUUID(), options: structuredClone(options) },
    ]);
    setNotice("Quick Setup added to Chain.");
  }
  function move(id: string, to: number) {
    setNodes((n) => {
      const from = n.findIndex((v) => v.id === id);
      if (from < 0 || to < 0 || to >= n.length) return n;
      const next = [...n];
      next.splice(to, 0, next.splice(from, 1)[0]);
      return next;
    });
  }
  const [restoredLoopSteps, setRestoredLoopSteps] = useState<Options[] | null>(
    null,
  );
  function plan(kind: "chain" | "loop") {
    let steps = nodes.map((n) => n.options);
    if (kind === "loop") {
      if (restoredLoopSteps) steps = restoredLoopSteps;
      else if (target === "current_preset") steps = [options];
      else if (target.startsWith("run:")) {
        const p = runPresets.find((p) => p.id === target.slice(4));
        steps = p ? [p.options] : [];
      } else if (target.startsWith("chain:")) {
        const p = presets.find((p) => p.id === target.slice(6));
        steps = p?.plan.steps || [];
      }
    }
    return {
      name: kind === "loop" ? `${name} · Loop` : name,
      kind,
      steps,
      cycles: kind === "loop" ? Math.max(1, cycles) : 1,
      limits,
      allow_generation: generate,
      ...(kind === "loop" && windowMode ? { window: windowMode } : {}),
      modulation:
        modulation.enabled || modulation.routes.length ? modulation : null,
      parent_id: parent,
    };
  }
  const swarm = useSwarmSetup({
    options,
    catalog,
    loop: () => plan("loop"),
    api: (path, body) => api(path, { body }),
    notice: setNotice,
    fail: setError,
    setBusy,
    onEditModulation: (index) => onEditAgentModulation(index),
    launched: (agents) => {
      setStarted((old) => [
        ...agents,
        ...old.filter((p) => !agents.some((a) => a.id === p.id)),
      ]);
      refreshKhipuFeed();
    },
  });
  const firstLoopStep: Options | null = plan("loop").steps[0] ?? null;
  const loopPermissions = useMemo(
    () => ({ allow_generation: generate, limits }),
    [generate, limits],
  );
  async function start(kind: "chain" | "loop") {
    setBusy(true);
    setError("");
    try {
      const value = plan(kind);
      const fingerprint = JSON.stringify(value);
      if (request.current?.fingerprint !== fingerprint)
        request.current = { fingerprint, id: crypto.randomUUID() };
      const p = await api("start", {
        body: { request_id: request.current.id, plan: value },
      });
      setStarted((old) => [p, ...old.filter((v) => v.id !== p.id)].slice(0, 6));
      request.current = null;
      refreshKhipuFeed();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    setBusy(true);
    setError("");
    try {
      const value = await api("presets", {
        body: { id: crypto.randomUUID(), plan: plan("chain") },
      });
      setSavedPresets((p) => [value, ...p]);
      refreshKhipuFeed();
      setNotice("Chain preset saved on this Mac.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function apply(value: ProgramPlan) {
    setNodes(
      value.steps.map((o: Options) => ({
        id: crypto.randomUUID(),
        options: structuredClone(o),
      })),
    );
    setName(value.name);
    setLimits(value.limits);
    setGenerate(value.allow_generation);
    setWindowMode(value.window);
    setModulation(sanitizeModulation(value.modulation) ?? emptyModulation());
    setParent(value.parent_id || null);
  }
  async function intervene(action: string) {
    if (!running || busy) return;
    setBusy(true);
    setError("");
    try {
      const v = await api(running.id + "/intervene", {
        body: {
          action,
          ...(action === "redirect" || action === "fork" ? { attention } : {}),
        },
      });
      if (action === "fork") {
        apply(v.plan);
        setNotice(
          "Fork prepared in Chain. Run it when the current execution has settled.",
        );
      } else {
        setStarted((p) => [v, ...p.filter((x) => x.id !== v.id)]);
        refreshKhipuFeed();
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const status = (
    <>
      {programs.filter(active).length > 1 && (
        <p>
          {programs.filter(active).length} agents active.{" "}
          <a href="/monitor">Monitor Swarm</a>
        </p>
      )}
      {running && (
        <div className="execution-status" role="status">
          <strong>{running.plan.name}</strong>
          <p>
            {running.status} · cycle {running.cycle}/{running.plan.cycles} ·
            step {running.step}/{running.plan.steps.length}
          </p>
          {running.waiting_for && <p>{running.waiting_for}</p>}
          <p>
            {running.budget?.operations_used || 0}/
            {running.plan.limits.max_operations} operations admitted
          </p>
          <div className="control-actions">
            <button
              disabled={busy}
              onClick={() =>
                intervene(
                  ["paused", "pausing"].includes(running.status)
                    ? "resume"
                    : "pause",
                )
              }
            >
              {["paused", "pausing"].includes(running.status)
                ? "Resume"
                : "Pause"}
            </button>
            <button disabled={busy} onClick={() => intervene("stop")}>
              Stop
            </button>
            <a
              href={
                "/history?execution=" + running.plan.kind + ":" + running.id
              }
            >
              Inspect ↗
            </a>
          </div>
        </div>
      )}
      {connectionError && <p role="status">{connectionError}</p>}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
    </>
  );
  const chainSection = (
    <>
      <Providers />
      <div className="control-presets">
        <label>
          Chain name
          <input
            maxLength={80}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label>
          Chain preset
          <select
            value=""
            onChange={(e) => {
              const p = presets.find((v) => v.id === e.target.value);
              if (p) apply(p.plan);
            }}
          >
            <option value="">Choose a saved chain</option>
            {presets.map((p) => (
              <option value={p.id} key={p.id}>
                {p.plan.name}
              </option>
            ))}
          </select>
        </label>
        <button disabled={busy || !nodes.length} onClick={save}>
          Save chain preset
        </button>
        {nodes.some((n) => directRoles(n.options).length > 0) && (
          <small>
            Chain presets keep source permissions. Use a snapshot to save the
            choices without permission.
          </small>
        )}
      </div>
      <ol className="chain-editor" aria-label="Ordered listening runs">
        {nodes.map((n, index) => (
          <li
            key={n.id}
            data-chain-index={index}
            draggable
            onDragStart={() => (dragged.current = n.id)}
            onDragEnd={() => (dragged.current = null)}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              if (dragged.current) move(dragged.current, index);
              dragged.current = null;
            }}
          >
            <button
              className="chain-position"
              aria-label={`Drag step ${index + 1}`}
              onPointerDown={(e) => {
                e.preventDefault();
                dragged.current = n.id;
                e.currentTarget.setPointerCapture(e.pointerId);
              }}
              onPointerUp={(e) => {
                const row = document
                  .elementFromPoint(e.clientX, e.clientY)
                  ?.closest("[data-chain-index]");
                if (row && dragged.current)
                  move(
                    dragged.current,
                    Number(row.getAttribute("data-chain-index")),
                  );
                dragged.current = null;
                if (e.currentTarget.hasPointerCapture(e.pointerId))
                  e.currentTarget.releasePointerCapture(e.pointerId);
              }}
              onPointerCancel={() => (dragged.current = null)}
            >
              {String(index + 1).padStart(2, "0")}
            </button>
            <div>
              <strong>{n.options.source.label}</strong>
              <StepRoles
                options={n.options}
                update={(options) =>
                  setNodes((old) =>
                    old.map((v) => (v.id === n.id ? { ...v, options } : v)),
                  )
                }
              />
              <p>
                {n.options.source.route_preset} · memory{" "}
                {n.options.memory === "record_audio" ? "+ audio" : "record"} ·
                reasoning {n.options.reasoning ? "on" : "off"} · generation{" "}
                {n.options.generation}
              </p>
            </div>
            <div className="chain-node-actions">
              <button
                aria-label={`Move step ${index + 1} up`}
                disabled={index === 0}
                onClick={() => move(n.id, index - 1)}
              >
                ↑
              </button>
              <button
                aria-label={`Move step ${index + 1} down`}
                disabled={index === nodes.length - 1}
                onClick={() => move(n.id, index + 1)}
              >
                ↓
              </button>
              <button onClick={() => load(structuredClone(n.options))}>
                Load
              </button>
              <button
                aria-label={`Remove step ${index + 1}`}
                onClick={() => setNodes((v) => v.filter((x) => x.id !== n.id))}
              >
                ×
              </button>
            </div>
          </li>
        ))}
      </ol>
      <small className="source-detail">
        {nodes.length
          ? "Drag steps or use ↑↓. Each step keeps its own source, modality and downstream configuration."
          : "Use “Send to chain” in Quick Setup to build an ordered sequence."}
      </small>
      <Toggle
        label="Generation permission"
        checked={generate}
        onChange={setGenerate}
      />
      <BoundaryControls value={limits} onChange={setLimits} />
      <BudgetSummary limits={limits} cycles={1} generate={generate} />
    </>
  );
  const loopSection = (
    <>
      <Providers />
      <div className="control-grid">
        <label>
          Loop material
          <select
            value={restoredLoopSteps ? "edited" : target}
            onChange={(e) => {
              setRestoredLoopSteps(null);
              setTarget(e.target.value);
            }}
          >
            {restoredLoopSteps && (
              <option value="edited" disabled>
                Independent loop steps
              </option>
            )}
            <option value="current_chain">Current chain</option>
            <option value="current_preset">Current Quick Setup</option>
            {runPresets.length > 0 && (
              <optgroup label="Run presets">
                {runPresets.map((p) => (
                  <option key={p.id} value={"run:" + p.id}>
                    {p.name}
                  </option>
                ))}
              </optgroup>
            )}
            {presets.length > 0 && (
              <optgroup label="Chain presets">
                {presets.map((p) => (
                  <option key={p.id} value={"chain:" + p.id}>
                    {p.plan.name}
                  </option>
                ))}
              </optgroup>
            )}
          </select>
        </label>
        <label>
          Maximum loop cycles
          <input
            type="number"
            min={1}
            max={24}
            value={cycles}
            onChange={(e) => {
              const next = Number(e.target.value);
              if (Number.isFinite(next))
                setCycles(Math.max(1, Math.min(24, Math.round(next))));
            }}
          />
        </label>
      </div>
      {restoredLoopSteps && (
        <small>
          This loop uses its own steps. Choose a different material to replace
          them.
        </small>
      )}
      {(() => {
        // The circuit the loop's runs carry: its first run's, as the loop would start it.
        const material = plan("loop").steps[0];
        return material ? (
          <div className="loop-circuit">
            {plan("loop").steps.map((step, index) => (
              <StepRoles
                key={index}
                options={step}
                update={(value) =>
                  setRestoredLoopSteps(
                    plan("loop").steps.map((s, i) => (i === index ? value : s)),
                  )
                }
              />
            ))}
            <CircuitReadinessView
              options={material}
              title="The circuit this loop's runs carry"
            />
            <p className="source-detail">
              <a
                href={stackPath("routing")}
                onClick={(event) => {
                  event.preventDefault();
                  openStackSection("routing");
                }}
              >
                Configure the circuit in Routing
              </a>
            </p>
          </div>
        ) : null;
      })()}
      <WindowModeControl
        value={windowMode}
        onChange={(value) => {
          setWindowMode(value);
          setModulation((m) => withWindowRoute(value, m));
        }}
      />
      {modulation.enabled && modulation.routes.length > 0 && (
        <p className="program-line">
          <StatusChip active>Modulation</StatusChip>
          <a href="#modulation">
            {modulation.routes.length} route
            {modulation.routes.length === 1 ? "" : "s"} apply to this loop
          </a>
        </p>
      )}
      <Toggle
        label="Permit generation in loop"
        checked={generate}
        onChange={setGenerate}
      />
      <BoundaryControls value={limits} onChange={setLimits} />
      <BudgetSummary limits={limits} cycles={cycles} generate={generate} />
      <details>
        <summary>Intervene in the active chain or loop</summary>
        <AttentionControls value={attention} onChange={setAttention} />
        <div className="control-actions">
          <button
            disabled={!running || busy}
            onClick={() => intervene("redirect")}
          >
            Redirect attention
          </button>
          <button disabled={!running || busy} onClick={() => intervene("fork")}>
            Fork to Chain
          </button>
        </div>
        <Help summary="About interventions">
          <p>
            Redirect changes the next attention decision. A fork prepares a new
            chain with its parent preserved; it starts only when you press Run.
          </p>
        </Help>
      </details>
      {programs.slice(0, 3).map((p) => (
        <p key={p.id} className="program-line">
          <StatusChip active={active(p)}>{p.status}</StatusChip>
          <a href={"/history?execution=" + p.plan.kind + ":" + p.id}>
            {p.plan.name}
          </a>
          {p.stopping_reason ? <small> · {p.stopping_reason}</small> : null}
        </p>
      ))}
    </>
  );
  return {
    plan,
    apply,
    restoreLoop: (
      value: Pick<ProgramPlan, "steps" | "cycles" | "window" | "modulation">,
    ) => {
      setRestoredLoopSteps(value.steps);
      setCycles(Math.max(1, Number(value.cycles) || 1));
      setWindowMode(value.window);
      setModulation(sanitizeModulation(value.modulation) ?? emptyModulation());
    },
    ...swarm,
    send,
    start,
    status,
    hasState: Boolean(running || connectionError || error || notice),
    chainSection,
    loopSection,
    busy,
    running,
    nodes,
    modulation,
    setModulation,
    firstLoopStep,
    loopPermissions,
  };
}
