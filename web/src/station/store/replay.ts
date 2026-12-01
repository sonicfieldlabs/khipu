/** Incremental following and a bounded set of replay checkpoints. */
import type { StationEvent } from "../contracts/types.ts";
import { applyEvent, createState, type StationState } from "./reduce.ts";

function copy(state: StationState): StationState {
  const result = {
    ...state,
    seen: new Set(state.seen),
    events: [...state.events],
    counts: { ...state.counts },
  };
  for (const name of ["lanes", "sources", "records", "programs"] as const)
    (result[name] as Map<string, unknown>) = new Map(
      [...state[name]].map(([key, value]) => [key, { ...value }]),
    );
  result.runSource = new Map(state.runSource);
  result.nodes = new Map(state.nodes);
  result.edges = new Map(state.edges);
  result.sounds = new Map(state.sounds);
  return result;
}

export class ReplayReducer {
  private events: StationEvent[] = [];
  private head = createState();
  private checkpoints = new Map<number, StationState>();
  private last: { cursor: number; value: StationState } | null = null;
  applied = 0;

  read(events: StationEvent[], cursor = events.length - 1): StationState {
    cursor = Math.max(-1, Math.min(cursor, events.length - 1));
    if (events !== this.events) {
      const extendsPrevious =
        events.length >= this.events.length &&
        this.events.every((event, i) => event === events[i]);
      if (!extendsPrevious) {
        this.head = createState();
        this.checkpoints.clear();
      }
      for (
        let i = extendsPrevious ? this.events.length : 0;
        i < events.length;
        i++
      ) {
        applyEvent(this.head, events[i]);
        this.applied++;
        if ((i + 1) % 2048 === 0) {
          this.checkpoints.set(i, copy(this.head));
          if (this.checkpoints.size > 4)
            this.checkpoints.delete(this.checkpoints.keys().next().value!);
        }
      }
      this.events = events;
      this.last = null;
    }
    if (this.last?.cursor === cursor) return this.last.value;
    let value: StationState;
    if (cursor === events.length - 1) value = copy(this.head);
    else {
      const at = [...this.checkpoints.keys()]
        .filter((i) => i <= cursor)
        .sort((a, b) => b - a)[0];
      value =
        at === undefined ? createState() : copy(this.checkpoints.get(at)!);
      for (let i = at === undefined ? 0 : at + 1; i <= cursor; i++)
        applyEvent(value, events[i]);
    }
    this.last = { cursor, value };
    return value;
  }
}
