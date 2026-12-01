import { useEffect, useState } from "react";
import { request } from "./api";

export type AgentAccess = {
  contract: string;
  revision: number;
  sources: { radio: boolean; pools: boolean; inputs: boolean };
  deciders: { local: boolean; external: boolean };
  generation: boolean;
  discovery: boolean;
  persons_notes: boolean;
  sessions: { own_word_hours: number };
  reports: boolean;
};

const path = "/api/owner/agents/access";

/** A Khipu that answers another shape (an older one) is read as unavailable, never guessed. */
function checked(value: AgentAccess): AgentAccess {
  if (
    value?.contract !== "khipu/agent-access/v2" ||
    typeof value.sources !== "object" ||
    typeof value.deciders !== "object" ||
    typeof value.sessions?.own_word_hours !== "number"
  )
    throw new Error("Agent access is unavailable from this Khipu");
  return value;
}

export const loadAgentAccess = (signal?: AbortSignal) =>
  request<AgentAccess>(path, {
    fallback: "Agent access is unavailable",
    signal,
  }).then(checked);

export const saveAgentAccess = (
  changes: Record<string, unknown>,
  expected_revision: number,
) =>
  request<AgentAccess>(path, {
    method: "PUT",
    body: { changes, expected_revision },
    fallback: "Agent access was not saved",
  }).then(checked);

type Row = {
  label: string;
  note: string;
  read: (a: AgentAccess) => boolean;
  change: (on: boolean) => Record<string, unknown>;
};

const ROWS: Row[] = [
  {
    label: "Radio stations",
    note: "An agent's order may name stations.",
    read: (a) => a.sources.radio,
    change: (on) => ({ sources: { radio: on } }),
  },
  {
    label: "Pools",
    note: "Pools and their files, the pool remote included.",
    read: (a) => a.sources.pools,
    change: (on) => ({ sources: { pools: on } }),
  },
  {
    label: "The computer's inputs",
    note: "The microphone or the interface. Off by default.",
    read: (a) => a.sources.inputs,
    change: (on) => ({ sources: { inputs: on } }),
  },
  {
    label: "Local deciders",
    note: "Recursion with AKOÚŌ, rules or the admitted local planner.",
    read: (a) => a.deciders.local,
    change: (on) => ({ deciders: { local: on } }),
  },
  {
    label: "Other deciders",
    note: "A reasoning provider that is not local. It receives the file names and station labels the moves carry. Off by default.",
    read: (a) => a.deciders.external,
    change: (on) => ({ deciders: { external: on } }),
  },
  {
    label: "Generation",
    note: "Soundings. Off by default.",
    read: (a) => a.generation,
    change: (on) => ({ generation: on }),
  },
  {
    label: "Discovery",
    note: "Searches for sounds. Off by default.",
    read: (a) => a.discovery,
    change: (on) => ({ discovery: on }),
  },
  {
    label: "A person’s notes and the accounts they became",
    note: "Off: an agent learns only that a note exists. On: it reads the note, marked as a person’s words; a decider may too.",
    read: (a) => a.persons_notes,
    change: (on) => ({ persons_notes: on }),
  },
  {
    label: "Reports",
    note: "An agent may write reports on sessions of this workspace.",
    read: (a) => a.reports,
    change: (on) => ({ reports: on }),
  },
];

/**
 * What an agent may reach through Khipu's server for agents, in this workspace. Only you can
 * change it: a request from an agent is refused, and every refusal names its switch.
 */
export function AgentAccessPanel() {
  const [value, setValue] = useState<AgentAccess | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    loadAgentAccess(controller.signal)
      .then(setValue)
      .catch((e) => {
        if (!controller.signal.aborted) setError((e as Error).message);
      });
    return () => controller.abort();
  }, []);
  async function save(changes: Record<string, unknown>) {
    if (!value) return;
    setBusy(true);
    setError("");
    try {
      setValue(await saveAgentAccess(changes, value.revision));
    } catch (e) {
      setError((e as Error).message);
      try {
        setValue(await loadAgentAccess());
      } catch {
        /* the error above is what the owner needs to read */
      }
    } finally {
      setBusy(false);
    }
  }
  if (!value)
    return <p role={error ? "alert" : undefined}>{error || "Reading…"}</p>;
  return (
    <fieldset disabled={busy}>
      <legend>What agents may reach in this workspace</legend>
      {ROWS.map((row) => (
        <label key={row.label}>
          <input
            type="checkbox"
            checked={row.read(value)}
            onChange={(e) => void save(row.change(e.target.checked))}
          />{" "}
          {row.label}
          <small> {row.note}</small>
        </label>
      ))}
      <label>
        Longest session an agent starts on its own word{" "}
        <input
          type="number"
          min={0}
          max={24}
          value={value.sessions.own_word_hours}
          aria-label="Hours an agent listens on its own word"
          onChange={(e) =>
            void save({
              sessions: {
                own_word_hours: Math.max(
                  0,
                  Math.min(24, Number(e.target.value) || 0),
                ),
              },
            })
          }
        />{" "}
        hours
      </label>
      <small>
        Longer sessions need your approval for that one order, given through the
        agent’s host. Only you can change these; a request from an agent is
        refused.
      </small>
      {error && <p role="alert">{error}</p>}
    </fieldset>
  );
}
