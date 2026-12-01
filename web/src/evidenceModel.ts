import type { World } from "./observatoryModel";
export type Coordinate = {
  id: string;
  record: string;
  lower: number;
  frequency: number;
  seconds: number;
  level: number;
  label: string;
};
export function coordinates(data: any): Coordinate[] {
  const bundle = data?.spectral;
  if (
    !Number.isFinite(bundle?.effective_rate_hz) ||
    bundle.effective_rate_hz <= 0 ||
    !Array.isArray(bundle.views)
  )
    return [];
  return bundle.views
    .filter(
      (v: any) =>
        v.state === "retained" &&
        Number.isFinite(v.settings?.f_max) &&
        Number.isFinite(v.settings?.fft_length) &&
        v.settings.f_max > 0 &&
        v.settings.fft_length > 0,
    )
    .slice(0, 64)
    .map((v: any, level: number) => ({
      id: `${data.record_id || "record"}:${v.view_id}`,
      record: data.record_id || "record",
      lower: v.settings.f_min ?? 0,
      frequency: v.settings.f_max,
      seconds: v.settings.fft_length / bundle.effective_rate_hz,
      level,
      label: `${data.record_id || "record"} · ${v.view_id} · ${v.kind} · ${v.for} · ${v.state}`,
    }));
}

export function influenceEdges(world?: World | null) {
  const listening = new Set(
    world?.nodes.filter((n) => n.kind === "listening").map((n) => n.id),
  );
  return (world?.edges || [])
    .filter(
      (e) =>
        e.kind === "influence" &&
        e.basis === "recorded" &&
        listening.has(e.source) &&
        listening.has(e.target),
    )
    .slice(0, 100);
}

export function withEvidence(world: World | null, data: any): World | null {
  if (!world || !data?.record_id) return world;
  const parent = "memory:" + data.record_id;
  const nodes = [...world.nodes],
    edges = [...world.edges];
  if (!nodes.some((n) => n.id === parent))
    nodes.push({
      id: parent,
      kind: "memory",
      label: data.record_id,
      record_id: data.record_id,
      status: "retained",
      stub: true,
    });
  const add = (
    id: string,
    kind: "aperture" | "spectral_view" | "pack",
    label: string,
    status: string,
  ) => {
    nodes.push({
      id,
      kind,
      label,
      status,
      record_id: data.record_id,
      detail:
        "Metadata inspected on demand; numeric arrays are not part of this field",
    });
    edges.push({
      id: id + ":record",
      source: parent,
      target: id,
      kind: "retained_evidence",
      basis: "recorded",
      reason: "Evidence metadata retained by this account",
    });
  };
  if (data.aperture)
    add(
      "aperture:record:" + data.record_id,
      "aperture",
      data.aperture.request?.mode || "Aperture",
      data.aperture.decision?.claim_status || "undetermined",
    );
  for (const v of (data.spectral?.views || []).slice(0, 64))
    add(
      `spectral:${data.record_id}:${v.view_id}`,
      "spectral_view",
      `${v.kind} · ${v.for} · ${v.view_id}`,
      v.state,
    );
  for (const key of Object.keys(data.packs || {}).slice(0, 16))
    add(`pack:${data.record_id}:${key}`, "pack", key, "retained");
  return { ...world, nodes, edges };
}
