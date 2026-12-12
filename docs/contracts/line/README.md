# The line

**Status:** **implemented and unit-tested** (1 December 2026), on stub owners; not qualified at
runtime. The desk's Line page and the phone's Line tab are not built yet. Part of
[Khipu - Centaur Listening System](../../listening-system.md). It extends the
[listening queue](../listening-queue/README.md), which keeps every rule it states. Modules:
`src/khipu/line.py`, the line's step in `src/khipu/transport.py` (`line_step`,
`resume_session`, `_dispatch_session`), and the yield, return and skip in
`src/khipu/sessions.py`.

## How this version holds it

- **One store.** The line's items are the queue's items, in the workspace's
  `listening-queue.sqlite3`; a session order is an item of kind `session` holding the validated
  order and its preview's digest. `next` is a flag on an item moved to the front.
- **A session item starts under the item's own id** (`ses_` and the item's 24 hex digits), so a
  dispatch that is repeated finds it and never starts a second session; the session's origin
  names the item (`queue_item`). At dispatch the order is prepared again: if it prepares to
  another digest (a pool changed, a preset changed) the item is refused with that reason.
- **Giving way.** The transport asks a running session to give way; the session finishes the
  window it is hearing (and, inside a file heard whole, the whole file), writes `yielded` and
  releases Control. It returns under the same id, with its cursor, from the transport's tick,
  and counts the time it gave away (`yielded_seconds`).
- **The agenda during a session.** While a session listens, an agenda entry that comes due is
  recorded as pending, not skipped; the session gives way, and the entry is dispatched at the
  next tick as if Khipu had been free.
- **Skip** ends the current window of a session (the move reads `skipped`, the session goes on to
  its next sound: the next station, file or input) or the current run. A program is not skipped:
  it is stopped from its own page.

Khipu hears one thing at a time. Everything else that is to be heard waits in the line: a sound
from the phone, a preset, a file, a session. The line moves when the current audio ends.

## `khipu/listening-line/v1`

An item is one of two kinds:

- **`listening`**: one run or one program, prepared exactly as a queue item is today (a preset,
  with an arrival or a pool file in place of its source, or an agent's prepared payload). Queue
  items are line items of this kind.
- **`session`**: a [session order](../listening-sessions/README.md), validated and digested.

```json
{
  "contract": "khipu/listening-line/v1",
  "id": "li_…",
  "kind": "session",
  "workspace": "ws_…",
  "digest": "sha256:…",
  "summary": {"label": "Three hours of the field folder", "sources": 2},
  "position": {"place": 2, "behind": ["li_…"]},
  "state": "waiting",
  "next": false,
  "origin": {"ingress": "tailnet", "device_label": "pocket", "agent": null},
  "queued_at": "…", "expires_at": "…"
}
```

### Order

The line is taken in this order:

1. **The agenda**, when an entry is due: at the next boundary, before anything waiting.
2. **Items marked `next`**, oldest first.
3. **Waiting items**, oldest first.
4. **The background**: an `open` session marked `background`, while nothing above waits.

### Boundaries

The current item yields only at a **boundary**: the end of a window of a station or an input, the
end of a file heard whole (or of its last asked window), the end of a pulse, the end of a step of
a program. Nothing is cut in the middle of a listening. When an item finishes, or the current one
reaches a boundary and something above it waits, the transport dispatches the next one from its
tick, with the queue's discipline:

- Only when admission is `running` and nothing else is active or unsettled.
- The item's digest is computed again; a changed one is refused.
- `dispatching` is written before the dispatch; the execution is born with the item's id, so an
  item starts once at most.
- A dispatch that raises is looked up: dispatched, refused, queued again (three times at most), or
  `needs_review` with an unresolved action, and admission stops until the owner reviews it.

### What yields to what

- **The background yields to everything.** When an item enters, the background finishes its
  current audio, writes `yielded`, and the item is heard. When the line is empty again, the
  background resumes with its memory and its sources.
- **A directed session is an item like any other.** What enters while it plays waits behind it.
- **"Next"** (`POST /api/owner/line/{id}/next`) puts an item in front: it is heard at the current
  item's next boundary, and the item it interrupted (a directed session, or the background)
  resumes after it. Only the owner marks an item `next`, from the desk or the phone; an agent's
  request to do so is refused.
- **"Skip"** (`POST /api/owner/line/skip`) ends the current listening now, not at a boundary, and
  the line moves on. The owner sends the displayed run ID in `run` and the session ID
  in `session` for a session window. A missing or changed target returns 409 and leaves
  playback alone. The record of a cut listening says it was skipped.

### States

| State | Means |
|---|---|
| `waiting` | In the line, with its place and what is ahead of it |
| `waiting_workspace` | It names a workspace that is not open. It waits for it and is never heard elsewhere |
| `dispatching` | Being started |
| `listening` | Being heard |
| `yielded` | A session that gave way at a boundary and will resume |
| `heard` | Done; the run, program or session it made is named |
| `refused` | With the owner's reason, verbatim |
| `cancelled` | Removed from the line by its owner or the agent that ordered it |
| `expired` | Not dispatched within 24 hours (a session order too); never heard |
| `needs_review` | Its dispatch is not known to have happened or not; held for the owner |

A restart leaves waiting items as they were, holds a `dispatching` item for review, and marks a
listening session `interrupted` (see sessions).

### Bounds

- 32 items besides the background. An order that would pass it is refused with the count.
- An order holds 8 KiB, an agent's prepared order 256 KiB, a session order 32 KiB.
- An item names its workspace. A workspace switch with items waiting for the closing workspace is
  allowed; they wait, say so, and expire on their own date.

### Routes

| | |
|---|---|
| `GET /api/owner/line` | the current item, the waiting items in order, the agenda's next entries with their time, the background, and the last settled items |
| `POST /api/owner/line` | an order: `{"kind": "listening", …}` as the queue's, or `{"kind": "session", "order": {…}, "digest": "…"}` |
| `POST /api/owner/line/{id}/next`, `…/cancel` | owner acts; an agent may cancel only what it ordered |
| `POST /api/owner/line/skip` | end the current listening now (classified `cancel`) |
| `GET /api/owner/queue`, `POST /api/owner/queue` | unchanged; they read and write items of kind `listening` |

`?request_id=` answers the item an order made, whatever became of it, as the queue does.

## What the line does not do

- It never hears two things at once and never cuts a listening at a boundary it invented.
- It never hears an item in another workspace than the one it names.
- It never dispatches an item twice, and never drops one without a state.
