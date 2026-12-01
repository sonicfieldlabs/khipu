import type { ModulationPlan } from "./modulation";
export type WindowMode = {
  mode: "fixed" | "range" | "listener_decides";
  minimum: number;
  maximum: number;
  seed: number;
};
export const defaultWindow: WindowMode = {
  mode: "fixed",
  minimum: 10,
  maximum: 20,
  seed: 0,
};
export function readWindow(value: unknown): WindowMode | undefined {
  if (!value || typeof value !== "object") return undefined;
  const w = value as WindowMode;
  if (
    !["fixed", "range", "listener_decides"].includes(w.mode) ||
    !Number.isFinite(w.minimum) ||
    !Number.isFinite(w.maximum) ||
    w.minimum < 1 ||
    w.maximum > 60 ||
    w.minimum > w.maximum ||
    !Number.isInteger(w.seed) ||
    w.seed < 0 ||
    w.seed > 4294967294
  )
    return undefined;
  return w;
}
export function withWindowRoute(
  w: WindowMode,
  m: ModulationPlan,
): ModulationPlan {
  const sources = m.sources.filter((s) => s.id !== "window-range");
  const routes = m.routes.filter((r) => r.id !== "window-range");
  if (w.mode !== "range") return { ...m, sources, routes };
  return {
    ...m,
    enabled: true,
    sources: [
      ...sources,
      {
        type: "random",
        id: "window-range",
        distribution: "uniform",
        seed: w.seed,
        rate_every_steps: 1,
        rate_every_seconds: null,
        smoothing: 0,
        walk_step: 0.1,
      },
    ],
    routes: [
      ...routes,
      {
        id: "window-range",
        source_id: "window-range",
        destination: "listening.seconds",
        amount: (w.maximum - w.minimum) / 59,
        offset: (w.minimum - 1) / 59,
        curve: "lin",
        slew_seconds: 0,
        mode: "set",
        gate: 0.5,
        edge: "level",
        hold_samples: 1,
        combine: "sum",
        options: null,
      },
    ],
  };
}
