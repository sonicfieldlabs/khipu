import { test } from "node:test";
import assert from "node:assert/strict";
import { coordinates, influenceEdges } from "../web/src/evidenceModel.ts";
import type { World } from "../web/src/observatoryModel.ts";
test("evidence coordinates are bounded and require declared scale", () => {
  assert.deepEqual(coordinates(null), []);
  const data = {
    spectral: {
      effective_rate_hz: 48000,
      views: Array.from({ length: 100 }, (_, i) => ({
        view_id: String(i),
        kind: "complex_stft",
        for: "native",
        state: "retained",
        settings: { f_max: 24000, fft_length: 480 },
      })),
    },
  };
  const points = coordinates(data);
  assert.equal(points.length, 64);
  assert.equal(points[0].seconds, 0.01);
  assert.equal(points[0].frequency, 24000);
});
test("co-listening never fabricates influence from shared sources or generation", () => {
  const nodes = [
    { id: "a", kind: "listening" },
    { id: "b", kind: "listening" },
    { id: "s", kind: "sound" },
  ];
  const edges = [
    {
      id: "shared",
      source: "a",
      target: "b",
      kind: "shared_analysis",
      basis: "recorded",
    },
    {
      id: "guess",
      source: "a",
      target: "b",
      kind: "influence",
      basis: "derived",
    },
    {
      id: "generation",
      source: "a",
      target: "s",
      kind: "influence",
      basis: "recorded",
    },
    {
      id: "receipt",
      source: "a",
      target: "b",
      kind: "influence",
      basis: "recorded",
    },
  ];
  assert.deepEqual(
    influenceEdges({ nodes, edges } as World).map((e) => e.id),
    ["receipt"],
  );
});
test("new evidence kinds remain visible in the field without native arrays", async () => {
  const { visibleWorld, fieldLayout } =
    await import("../web/src/observatoryModel.ts");
  const nodes = ["aperture", "spectral_view", "pack", "agenda", "snapshot"].map(
    (kind) => ({ id: kind, kind, label: kind }),
  );
  const view = visibleWorld(
    { nodes, edges: [] } as unknown as World,
    "field",
    null,
    false,
  );
  assert.equal(view.nodes.length, 5);
  const points = fieldLayout(view.nodes, "evidence");
  assert.equal(points.size, 5);
  for (const point of points.values())
    assert.ok(Number.isFinite(point.x) && Number.isFinite(point.y));
});
test("omitted views never become supported analysis marks", () => {
  assert.deepEqual(
    coordinates({
      spectral: {
        effective_rate_hz: 48000,
        views: [
          {
            view_id: "omitted",
            state: "omitted",
            settings: { f_max: 24000, fft_length: 480 },
          },
        ],
      },
    }),
    [],
  );
});
