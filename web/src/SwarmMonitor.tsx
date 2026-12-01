import { useState } from "react";
import {
  AttentionControls,
  BudgetSummary,
  defaultAttention,
} from "./AttentionControls";
import { scoped } from "./api";
import { StatusChip } from "./ui";
const active = (s: string) =>
  ["running", "paused", "pausing", "stopping"].includes(s);
const api = scoped("/api/owner/programs/", "Agent intervention unavailable");
function Agent({ agent, onChange }: { agent: any; onChange: () => void }) {
  const [attention, setAttention] = useState(
      agent.plan.attention || defaultAttention,
    ),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [fork, setFork] = useState<any>(null);
  async function intervene(action: string) {
    setBusy(true);
    setError("");
    try {
      const v = await api(`${agent.id}/intervene`, {
        body: {
          action,
          ...(["redirect", "fork"].includes(action) ? { attention } : {}),
        },
        limit: 2 * 1024 * 1024,
      });
      if (action === "fork") setFork(v.plan);
      onChange();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const run = agent.current_run,
    discovery = agent.discovery_current;
  const path = agent.paths?.find((p: any) => active(p.status));
  const pending = path?.moves?.findLast?.((m: any) => m.status === "running");
  const stage = !active(agent.status)
    ? agent.stopping_reason || agent.status
    : agent.status !== "running"
      ? agent.status
      : discovery?.waiting_for
        ? `Queued · ${discovery.waiting_for}`
        : run?.waiting_for
          ? `Queued · ${run.waiting_for}`
          : discovery?.stage ||
            pending?.action ||
            run?.stage ||
            "Preparing next cycle";
  return (
    <article className="swarm-agent">
      <div className="section-heading">
        <h4>{agent.plan.name}</h4>
        <StatusChip active={active(agent.status)}>{agent.status}</StatusChip>
      </div>
      {agent.plan.role && agent.plan.role !== "custom" && (
        <small>Attention role · {agent.plan.role}</small>
      )}
      {run?.results?.analysis_receipt?.reused && (
        <small>
          Shared observation from {run.results.analysis_receipt.producer_run_id}
          ; independent attention path.
        </small>
      )}
      {run?.results?.acoustic_retrieval && (
        <small>
          Acoustic route · {run.results.acoustic_retrieval.status} ·{" "}
          {run.results.acoustic_retrieval.results.length} candidates
        </small>
      )}
      {run?.results?.generation_review && (
        <small>Generated descendant reviewed separately.</small>
      )}
      <p role="status" className="agent-activity">
        {stage}
      </p>
      <p>
        Cycle {agent.cycle}/{agent.plan.cycles} ·{" "}
        {agent.plan.discovery
          ? "Discovery"
          : `step ${agent.step}/${agent.plan.steps.length}`}{" "}
        · {agent.budget?.operations_used || 0}/
        {agent.plan.limits.max_operations} operations ·{" "}
        {Math.round(agent.budget?.elapsed_seconds || 0)} /{" "}
        {agent.plan.limits.time_seconds}s
      </p>
      <small className="source-detail">
        {agent.plan.discovery
          ? `${agent.plan.discovery.count} sounds per cycle · preview listening ${agent.plan.discovery.auto_listen ? "on" : "off"}`
          : agent.plan.steps.map((s: any) => s.source.label).join(" → ")}
      </small>
      <div className="control-actions">
        <button
          disabled={busy || !active(agent.status)}
          onClick={() =>
            intervene(
              ["paused", "pausing"].includes(agent.status) ? "resume" : "pause",
            )
          }
        >
          {["paused", "pausing"].includes(agent.status) ? "Resume" : "Pause"}
        </button>
        <button
          disabled={busy || !active(agent.status)}
          onClick={() => intervene("stop")}
        >
          Stop
        </button>
        <a href={`/history?execution=loop:${agent.id}`}>Inspect trajectory ↗</a>
      </div>
      <details>
        <summary>Attention and interventions</summary>
        <AttentionControls value={attention} onChange={setAttention} />
        <div className="control-actions">
          <button
            disabled={busy || !active(agent.status)}
            onClick={() => intervene("redirect")}
          >
            Redirect
          </button>
          <button disabled={busy} onClick={() => intervene("fork")}>
            Prepare fork
          </button>
        </div>
        {fork && (
          <>
            <small>
              Fork prepared with its parent link. Add it to Swarm to start it
              within the three-agent limit.
            </small>
            <button
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent("swarm-fork", { detail: fork }),
                )
              }
            >
              Add fork to Swarm
            </button>
          </>
        )}
        <BudgetSummary
          limits={agent.plan.limits}
          cycles={agent.plan.cycles}
          generate={agent.plan.allow_generation}
        />
        {agent.paths?.map((p: any) => (
          <p key={p.id}>
            <a href={`/history?execution=attention:${p.id}`}>
              Attention events, comparisons and memory landmarks ↗
            </a>
          </p>
        ))}
      </details>
      {error && <p role="alert">{error}</p>}
    </article>
  );
}
export function SwarmMonitor({
  swarms,
  onChange,
}: {
  swarms: any[];
  onChange: () => void;
}) {
  const visible = swarms.filter((s) => active(s.status));
  const list = visible.length ? visible : swarms.slice(0, 1);
  return (
    <section className="swarm-monitor" aria-labelledby="swarm-monitor-title">
      <div className="section-heading">
        <h3 id="swarm-monitor-title">Swarm</h3>
        <StatusChip active={visible.length > 0}>
          {visible.reduce(
            (n, s) => n + s.agents.filter((a: any) => active(a.status)).length,
            0,
          )}{" "}
          / 3 active agents
        </StatusChip>
      </div>
      {!list.length && (
        <p className="source-detail">
          No Swarm runs yet. Prepare loops in{" "}
          <a href="#signals">Signals → Swarm</a>.
        </p>
      )}
      {list.map((s) => (
        <div key={s.id}>
          <p>
            <a href={`/history?execution=swarm:${s.id}`}>
              {s.name} · complete lineage ↗
            </a>{" "}
            · {s.status}
          </p>
          <div className="swarm-grid">
            {s.agents.map((a: any) => (
              <Agent key={a.id} agent={a} onChange={onChange} />
            ))}
          </div>
        </div>
      ))}
      <small className="source-detail">
        Queued agents keep their time limits; an admitted owner action can
        settle after pause or stop.
      </small>
    </section>
  );
}
