import { Operation } from "./HarnessHistory";
import { roleLabel } from "./harness";
import { useEffect, useState } from "react";
import { request } from "./api";

type Decision = {
  harness?: import("./khipuSettings").HarnessTarget<"decision">;
  effort?: string;
  operation?: string;
  abstained?: boolean;
  id: string;
  step: number;
  offered: { id: string; action: string; label: string }[];
  chosen: string | null;
  decider: {
    kind?: string;
    provider?: string | null;
    fallback_from?: string | null;
  };
  mark?: { mark: "kept" | "would_choose"; candidate: string | null } | null;
};

/**
 * A recursive session's decisions (docs/contracts/decisions): what was offered, what was chosen
 * and by which decider, and the owner's mark: kept, or the candidate the owner would choose.
 */
export function SessionDecisions({ session }: { session: string }) {
  const [decisions, setDecisions] = useState<Decision[] | null>(null);
  const [said, setSaid] = useState("");
  const load = () =>
    request<{ decisions: Decision[] }>(
      `/api/owner/sessions/${encodeURIComponent(session)}/decisions`,
    )
      .then((v) => setDecisions(Array.isArray(v?.decisions) ? v.decisions : []))
      .catch((e) => setSaid((e as Error).message));
  useEffect(() => {
    void load();
  }, [session]);
  async function mark(d: Decision, value: string) {
    setSaid("");
    try {
      await request(`/api/owner/decisions/${encodeURIComponent(d.id)}/mark`, {
        method: "PUT",
        body:
          value === "kept"
            ? { mark: "kept" }
            : { mark: "would_choose", candidate: value },
      });
      await load();
    } catch (e) {
      setSaid((e as Error).message);
    }
  }
  async function exportAll() {
    setSaid("");
    try {
      const value = await request<{ name: string; lines: number }>(
        "/api/owner/decisions/export",
        { body: { session } },
      );
      setSaid(
        `Exported ${value.lines} decision${value.lines === 1 ? "" : "s"} to the workspace's exports (${value.name}).`,
      );
    } catch (e) {
      setSaid((e as Error).message);
    }
  }
  if (!decisions) return <p className="meta">{said || "Reading…"}</p>;
  if (decisions.length === 0)
    return <p className="meta">This session made no decision.</p>;
  return (
    <div className="session-decisions">
      <ol className="plain-list">
        {decisions.map((d) => {
          const chosen = d.offered.find((c) => c.id === d.chosen);
          const by = d.decider.provider ?? d.decider.kind ?? "";
          return (
            <li key={d.id} className="line-row">
              <span className="line-place mono">{d.step}</span>
              <span className="line-what">
                <span className="line-label">
                  {chosen ? chosen.label : "No move chosen"}
                </span>
                <span className="meta">
                  {d.harness
                    ? roleLabel(d.harness, d.effort) + " · external text"
                    : by}
                  {d.abstained ? " · abstained" : ""}
                  {d.decider.fallback_from
                    ? ` (fell back from ${d.decider.fallback_from})`
                    : ""}{" "}
                  · {d.offered.length} offered
                </span>
              </span>
              {d.operation && (
                <Operation
                  operation={d.operation}
                  label="Decision receipt and rationale"
                />
              )}
              {chosen && (
                <select
                  aria-label={`Your mark on decision ${d.step}`}
                  value={
                    d.mark?.mark === "kept" ? "kept" : (d.mark?.candidate ?? "")
                  }
                  onChange={(e) =>
                    e.target.value && void mark(d, e.target.value)
                  }
                >
                  <option value="">Not marked</option>
                  <option value="kept">Kept: the right move</option>
                  {d.offered
                    .filter((c) => c.id !== d.chosen)
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        I would choose: {c.label}
                      </option>
                    ))}
                </select>
              )}
            </li>
          );
        })}
      </ol>
      <button type="button" onClick={() => void exportAll()}>
        Export these decisions
      </button>
      {said && <p role="status">{said}</p>}
    </div>
  );
}
