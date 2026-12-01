import assert from "node:assert/strict";
import { test } from "node:test";
import type { StationEvent } from "../web/src/station/contracts/types.ts";
import { reduceEvents } from "../web/src/station/store/reduce.ts";
import { logLines } from "../web/src/station/text/lines.ts";

/** A circuit's events as Khipu's projection writes them (`circuit_events`). */
function event(
  index: number,
  kind: string,
  family: StationEvent["family"],
  facts: Record<string, unknown>,
  provider?: string,
): StationEvent {
  return {
    contract: "telar/station-event/v1",
    id: `ev_${String(index).padStart(24, "0")}`,
    family,
    kind,
    actor: provider
      ? { role: "router", deployment: { provider } }
      : { role: "coordinator" },
    subject: { owner: "telar", kind: "attention", id: "chain-circuit" },
    refs: { chain: "chain-circuit" },
    clock: { kind: "execution", at: `2026-11-13T17:0${index}:00+00:00` },
    order_at: `2026-11-13T17:0${index}:00+00:00`,
    order_basis: "native_clock",
    basis: "reconstructed_from_receipt",
    status: "complete",
    facts,
    evidence: { store: "station/situated/chains.sqlite3", locator: "x" },
  } as StationEvent;
}

const events = [
  event(
    1,
    "listening.circuit_move",
    "listening",
    {
      move: "relisten_same",
      layer: "focused",
      depth: 0,
      ear: "signal-inspection-listening",
      confidence: "high",
      station: "locustream_1010",
      new_window: false,
      held: true,
    },
    "akouo",
  ),
  event(
    2,
    "listening.circuit_move",
    "listening",
    {
      move: "switch_source",
      layer: "general",
      station: "locustream_2588",
      new_window: true,
      held: false,
    },
    "local_ecology",
  ),
  event(3, "signal.station_cooled", "signal", {
    station: "locustream_2588",
    cooled_until_window: 3,
    failures_in_a_row: 1,
  }),
  event(4, "listening.window_released", "listening", {
    owner: "oida",
    listenings: 2,
    audio_deleted: true,
  }),
  event(5, "listening.circuit_move", "listening", { move: "a word not known" }),
];

test("a circuit's moves read in the Station's own words", () => {
  const lines = logLines(reduceEvents(events));
  const text = lines.map((line) => line.text);
  assert.equal(
    text[0],
    "Heard the window again · locustream_1010 · focused · signal inspection · high confidence · held window · decided by akouo",
  );
  assert.equal(
    text[1],
    "Moved to a station · locustream_2588 · general · decided by local_ecology",
  );
  assert.equal(
    text[2],
    "Station cooled after a failed capture · locustream_2588 · until window 3 · 1 in a row",
  );
  assert.equal(text[3], "Held window released · 2 listenings · audio deleted");
  assert.equal(text[4], "Circuit move", "an unknown move word is not echoed");
  for (const line of text)
    assert.ok(!/undefined|NaN|\[object/.test(line), line);
});

test("a new window names its station as the source in use; a held one does not", () => {
  const state = reduceEvents(events);
  assert.deepEqual([...state.sources.keys()], ["station:locustream_2588"]);
  assert.equal(state.sources.get("station:locustream_2588")?.uses, 1);
});
