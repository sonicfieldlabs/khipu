# The listening queue, the order's origin and the brief

Three contracts that let a listening be ordered while Khipu is busy and say, in a few kilobytes,
what Khipu is doing. Modules: `src/khipu/listening_queue.py`, `src/khipu/preparation.py`,
`src/khipu/monitoring_brief.py`, and the dispatch in `src/khipu/transport.py`.

Implemented in source and unit-tested. Not runtime-qualified with a real model.

## `khipu/listening-queue/v1`

A queue item is an exact preparation: the options of a run or the plan of a program, their
digest, the preset they came from, where the order entered and when it expires. Nothing is
interpreted when the item is dispatched. The queue lives in the workspace, beside the transport.

**Ordering.** `POST /api/owner/queue` takes an order, never loose options:

```json
{
  "preset": "quiet-room",
  "arrival_id": "arr_…",
  "window": {"mode": "first", "seconds": 60},
  "request_id": "…",
  "device_label": "pocket recorder",
  "confirm_outside": false,
  "dry_run": false
}
```

- `preset` names an existing run or program preset. With `arrival_id`, that arrival replaces the
  preset's source and the preset's listening settings stay. Without one, the preset is launched
  as it is.
- `window.mode` is `first` (from the start), `at` (a chosen `start_seconds`) or `whole`. A whole
  sound is heard as a chain with one step per consecutive window, 24 at most; an order that would
  need more is refused, with the number said. A sound that fits in one window is a plain run.
- `dry_run` prepares and answers with what would be queued (`passes`, `outside`) and holds
  nothing.
- **The local envelope.** The preparation is read by the same function that bounds agents,
  without the parts that bound an agent alone. When the preset uses a reasoning provider that is
  not local, reads the web, allows external or cloud audio, generates, routes decisions or
  explores with Discovery, the order is refused with those reasons until it is sent again with
  `confirm_outside: true`. The confirmation belongs to that one order.
- The effect is `configure`: an order is accepted while a run is active and while the transport
  is paused or stopped. There is one path for "listen now" and "queue": the order is always held,
  and the transport starts it from its own tick, at once when Khipu is free.
- `request_id` becomes the id of the run or program. The same id with the same preparation
  answers with the item it made; with another preparation, or when it already names an
  execution, it is refused. Absent, the item's own id is used.
- The queue holds 32 items. An item not dispatched within 24 hours expires unheard.
- An order holds 8 KiB. An agent's order, which carries the whole preparation, holds 256 KiB: a
  program of 24 steps is about 40 KiB.

**Dispatch.** In `Transport.tick()`, after the agenda and with its discipline:

1. Only when admission is `running` and nothing is active, requested or unsettled. The agenda
   goes first; the queue waits for what it started.
2. The oldest item. Its digest is computed again; a changed payload is refused.
3. Owner preflight. What an owner refuses is known: the item is `refused` and the queue goes on.
   An owner that does not answer is not a refusal: the item stays `queued` and the queue asks
   again after a pause.
4. `dispatching` is written before the dispatch. The execution is born with the item's request
   id, which Control and the programs admit once, so an item starts one execution at most.
5. If the dispatch raises, Khipu looks for the execution. It exists and names this item: the item
   is `dispatched`. It does not exist and the refusal is known: the item is `refused`, or queued
   again (three times at most) when Control was occupied. Anything else is not known: the item is
   `needs_review`, an unresolved action `queue-<id>` is recorded, and admission stops until the
   operator reviews it.

A restart leaves queued items as they were. An item found `dispatching` after a restart is held
for review and never dispatched again. Pausing or stopping the transport holds the queue and
loses nothing.

**States.** `queued`, `dispatching`, `dispatched`, `refused`, `needs_review`, `cancelled`,
`expired`. `POST /api/owner/queue/{id}/cancel` and `…/first` apply to queued items only.
`GET /api/owner/queue` answers the open items in dispatch order, the last settled ones, and the
presets an order may name (id, name and kind only). With `?request_id=…` it also answers
`requested`: the item that order made, whatever became of it and however long ago, or `null`. A
sender that lost the answer to an order asks there before it orders again.

An arrival named by a queued item is `queued`: it is not dismissed and does not expire until the
item is dispatched, cancelled, refused or expired. The hold is written on the arrival with the
item, the workspace whose queue holds it and the date the item expires, and it ends on that date
by itself. So an expiry that nothing released, or an order waiting in the queue of a workspace
that is not open, never keeps an arrival queued for more than those 24 hours.

Once dispatched, a run marks the arrival while it listens. A program (a sound heard whole is a
chain of windows) holds it itself from its first window to its last, so it reads `listening`
throughout and is not dismissed between two windows.

## The order's origin (`request_origin`)

A run or a program may carry where its order entered:

| Field | |
|---|---|
| `ingress` | `loopback` or `tailnet`, read by the server from the request. Never taken from the caller |
| `device_label` | What the operator calls the device that gave the order. Attribution, never authentication |
| `queued_at`, `dispatched_at` | When the order was held and when it was dispatched |
| `queue_item`, `arrival_id` | The item that held it and the arrival it listens to |
| `agent` | `agent:<label>` when the order named its agent (`X-Khipu-Agent`), queued or started at once. Attribution, never authentication |
| `session` | `ses_…`: the session whose window this run hears (see [sessions](../listening-sessions/README.md)) |

`POST /api/owner/control/run` and `POST /api/owner/programs/start` record `ingress` too, and
`agent` when the request names one, so every run made from now on says where it was ordered.
Runs made before carry no `request_origin` and read as before. `initiator_class` and
`centaur/action-authority/v1` are unchanged: an order is the operator's, `operator_manual`,
unless it names an agent; then a run starts as `model_proposed_admitted`, whatever its body
says. A program has no initiator class: it carries `request_origin.agent`, and its runs are
`schedule_program_dispatch` as for any program.

An agent's order (`khipu-mcp`, `start_listening` with `enqueue`) carries `prepared` instead of a
preset: `{"kind": "run", "options": …}` or `{"kind": "program", "plan": …}`, exactly as the agent
prepared and digested it, with no window of its own. It is accepted only with `X-Khipu-Agent`, is
validated against the same contracts, holds the one arrival it names, and is refused outside the
local envelope unless the order confirms it, which the agent's host does only with its owner's
approval. The history export and the Station projection read
runs through their own allowlists and carry none of it.

## `khipu/monitoring-brief/v1`

`GET /api/owner/monitoring/brief`: the transport's mode and whether something awaits review, what
runs (id, source label, stage, what it waits for, since when), the program and its step, the
latest programs (id, name, kind, status, step, cycle) so the runs each made can be read together,
the
queue with its next items, the count of arrivals in each state (all of them, counted without
reading a receipt) and of those not yet listened to, and the last five results
with their status. States, stages, labels, ids and counts only. No listening or reasoning text:
that is read from the run and the record, which keep their own disclosure boundary.
