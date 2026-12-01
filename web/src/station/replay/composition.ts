/**
 * What a trace was made of, read from its own events: the sources and routes it
 * admitted, the deployments that acted in each role, the plan, the modulation,
 * and the counts in the paper's units. A count is of events, not of findings.
 */
import type { StationEvent } from "../contracts/types.ts";
import { isFailure } from "../store/reduce.ts";

export interface Composition {
  sources: [string, number][];
  routes: [string, number][];
  modes: [string, number][];
  retention: [string, number][];
  deployments: {
    role: string;
    provider?: string;
    model?: string;
    count: number;
  }[];
  programs: {
    kind: string;
    role?: string;
    cycles?: number;
    steps?: number;
    generation?: boolean;
    modulated?: boolean;
  }[];
  modulation: [string, number][];
  counts: {
    runs: number;
    passes: number;
    accounts: number;
    reuses: number;
    relistens: number;
    decisions: number;
    routed: number;
    renders: number;
    records: number;
    failures: number;
    stopped: number;
  };
}

const tally = (values: (string | undefined)[]) => {
  const out = new Map<string, number>();
  for (const value of values)
    if (value) out.set(value, (out.get(value) ?? 0) + 1);
  return [...out.entries()].sort(
    (a, b) => b[1] - a[1] || a[0].localeCompare(b[0]),
  );
};
const s = (value: unknown) => (typeof value === "string" ? value : undefined);

export function compose(events: StationEvent[]): Composition {
  const admitted = events.filter((e) => e.kind === "run.admitted");
  const deployments = new Map<
    string,
    { role: string; provider?: string; model?: string; count: number }
  >();
  for (const event of events) {
    const deployment = event.actor?.deployment;
    const role = event.actor?.role;
    if (!deployment || !role || event.kind.endsWith(".requested")) continue;
    const key = `${role}|${deployment.provider ?? ""}|${deployment.model ?? ""}`;
    const row = deployments.get(key) ?? {
      role,
      provider: deployment.provider,
      model: deployment.model,
      count: 0,
    };
    row.count += 1;
    deployments.set(key, row);
  }
  const count = (kind: string) => events.filter((e) => e.kind === kind).length;
  return {
    sources: tally(admitted.map((e) => s(e.facts?.source_kind))),
    routes: tally(admitted.map((e) => s(e.facts?.route_preset))),
    modes: tally([
      ...admitted.map((e) => s(e.facts?.listening_mode)),
      ...events
        .filter((e) => e.kind === "listening.relisten")
        .map((e) => s(e.facts?.listening_mode)),
    ]),
    retention: tally(admitted.map((e) => s(e.facts?.retention_mode))),
    deployments: [...deployments.values()].sort(
      (a, b) => a.role.localeCompare(b.role) || b.count - a.count,
    ),
    programs: events
      .filter((e) => e.kind === "program.started")
      .map((e) => ({
        kind: s(e.facts?.program_kind) ?? e.subject.kind,
        role: s(e.facts?.role),
        cycles:
          typeof e.facts?.cycles_planned === "number"
            ? e.facts.cycles_planned
            : undefined,
        steps:
          typeof e.facts?.steps_planned === "number"
            ? e.facts.steps_planned
            : undefined,
        generation:
          typeof e.facts?.allow_generation === "boolean"
            ? e.facts.allow_generation
            : undefined,
        modulated: e.facts?.modulated === true,
      })),
    modulation: tally(
      events
        .filter((e) => e.kind === "modulation.applied")
        .flatMap((e) =>
          Array.isArray(e.facts?.destinations)
            ? (e.facts.destinations as string[])
            : [],
        ),
    ),
    counts: {
      runs: admitted.length,
      passes: events
        .filter((e) => e.kind === "listening.account_retained")
        .reduce(
          (total, e) =>
            total + (typeof e.facts?.passes === "number" ? e.facts.passes : 0),
          0,
        ),
      accounts: count("listening.account_retained"),
      reuses: count("listening.analysis_reused"),
      relistens: count("listening.relisten"),
      decisions: count("reasoning.decision_completed"),
      routed: count("routing.admitted") + count("routing.refused"),
      renders: count("sounding.rendered"),
      records: count("memory.record_retained"),
      failures: events.filter(isFailure).length,
      stopped: events.filter(
        (e) => e.kind.endsWith(".ended") && e.status === "stopped",
      ).length,
    },
  };
}
