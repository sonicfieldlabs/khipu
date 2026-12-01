# Khipu - Centaur Listening System

**Status: designed 30 November 2026; implemented and unit-tested by 1 December 2026,** with the
desk's and the phone's pages checked in a browser on stub owners. Nothing here is qualified at
runtime with models yet. Each contract says what it changes and what it keeps, and what of it is
not built.

## One instrument, three hands

One Khipu runs on one computer. The desk (Khipu's own pages), the phone (Khipu Remote) and an
agent (through `khipu-mcp`) are three ways into the same things: the sources, the line, the
session and the records. None has a path of its own. An order from any of them is the same typed
order, prepared, shown and admitted the same way, and recorded with where it entered and who gave
it. Beside the instrument, a relay hands each closed session to whatever local receiver the owner
names.

```
   desk ────┐                         ┌── sources: radio · pools · inputs
   phone ───┼──▶  the line  ──▶  the session ──▶ records (akousmata)
   agent ───┘        ▲                │                 │
                     └── recursion ◀──┘                 └──▶ relay ──▶ a local receiver
```

## The parts

| Part | Contract | What it is |
|---|---|---|
| Pools | [`khipu/pool/v1`](contracts/pools/README.md) | Named sets of folders inside the allowed roots, plus the pool `remote` that holds what the phone sends |
| Sessions | [`khipu/session-order/v1`, `khipu/session/v1`, `khipu/session-brief/v1`, `khipu/session-report/v1`](contracts/listening-sessions/README.md) | One object for every long listening, over stations, pools and inputs in any mix, with its timing said at the start |
| The line | [`khipu/listening-line/v1`](contracts/line/README.md) | Everything that is to be heard waits here. One thing is heard at a time and the line moves when the current audio ends |
| Recursion and deciders | [`khipu/decision-record/v1`, `khipu/decision-mark/v1`, `khipu/decision-export/v1`, `khipu/decision-exercises/v1`](contracts/decisions/README.md) | What was heard may decide what is heard next. Who decides, among which moves, and the record that lets a model learn from it later |
| Orders in plain words | [`khipu/direction/v1`](contracts/listening-sessions/README.md#orders-in-plain-words) | A sentence becomes a typed order through the local planner and is shown before anything starts |
| What agents may reach | [`khipu/agent-access/v2`](contracts/agent-access/README.md) | The owner's switches, per workspace |
| The relay | [`khipu/relay/v1`](contracts/relay/README.md) | A closed session handed once to a receiver on this computer. Khipu names no site |

## Rules the whole system keeps

Every contract above states the rules that concern it. Together they are these, and a change
that breaks one is a defect, whatever else it gains:

1. **One ear.** One thing is heard at a time, and the line moves only when the current audio
   ends: the end of a window of a station or an input, the end of a file heard whole, the end of
   a pulse. Nothing is cut in the middle of a listening, except by the owner's "skip".
2. **Once.** An order is dispatched once. An outcome that is not known is read back, never
   repeated.
3. **Language proposes, the order disposes.** Nothing starts from a sentence or from a model's
   proposal. Only a typed order, shown and admitted by its owner, starts a listening.
4. **Its own workspace.** An item is heard only in the workspace it names. A change of workspace
   or of session is said, never done silently.
5. **A state for everything.** Every item, session and hand-off has a state a person or an agent
   can read. Nothing is dropped or rerouted without saying so.
6. **Fixed or decided, and said.** With recursion off no model decides, and the record says the
   policy was fixed. With it on, the decider chooses only among the moves offered, with their
   arguments fixed, and every candidate and the choice are on the record.
7. **A person's words stay theirs.** A person's notes enter no decider's and no agent's context
   unless the owner's switch allows it, and then they are marked as a person's.
8. **Switches bound agents.** An agent reaches only what the owner's switches allow. Inputs and
   generation are off until the owner turns them on, and every refusal says which switch.
9. **Terms travel.** A station's audio never leaves this computer. Nothing is handed to the relay
   for a session marked private, and what is handed follows the grants, the releases and the
   terms that already govern it.
10. **Nothing private in the source.** The source, the tests, the documents and the commit
    messages name no private site, no host or tailnet name and no credential.
11. **A said end.** A session always ends in a said state, and a stop or a restart leaves it
    readable, to be continued or closed.
12. **Records keep their names.** Existing contracts and stored records keep their ids. A field
    that a stored record lacks is a new version beside the old one, never an edit of the old.
13. **Colour from tokens.** Every colour comes from the design tokens and passes the gates in
    both themes ([DESIGN.md](../DESIGN.md)).
14. **What was seen.** A record or a document claims only what was seen, and says whether it was
    implemented, unit-tested or qualified at runtime.

## What the existing contracts keep

| Contract | What stays | What changes |
|---|---|---|
| Listening queue (`khipu/listening-queue/v1`) | Its routes, its items, once-only dispatch, review after an unclear outcome, the 32 items and the 24 hours, the arrival hold | Its items become the line's items of kind `listening`. The line adds sessions, a background, "next" and dispatch at a boundary. `GET /api/owner/queue` keeps answering as today |
| Arrivals (`khipu/arrival/v1`) | The receipt, the digest, the declared sheet, the note and who may write it, the copy checked before listening | Retention becomes a setting: kept until removed by default (the pool `remote`), or so many days after the last listening as today. A full store refuses a new send with its reason; it never deletes to make room |
| Run options and program plans | Every field and bound: a window of at most 60 seconds (20 for the microphone), a run of at most four hours and 200 operations, a program of at most 24 steps and cycles | A session is made of runs and is not one, so its length is not a run's. Runs a session makes name it (`session_id`) |
| Circuits (`StationRules`, `earworm/listening-circuit/v1`, `earworm/run-memory/v1`) | The station rules, the moves, the held window, the record of every move, the run memory | A circuit becomes one way a session hears stations. Its `session_windows` and `session_hours` stay for a circuit started as today; a session sets its own bounds |
| Folder sweeps and the folder index | The index, its limits (96 MiB a file; 1 GiB, 10,000 entries and 60 seconds a scan), `folder:<id>` references, the digest check before listening | A pool names folders the index reads. A file of a pool may be heard whole as windows inside a session, however long it is |
| The agenda | Saved configurations at set times, dispatched before the queue | Shown in the line's view with their time; dispatched at the next boundary |
| The Station's settings and publications | Every stream, content and audio setting, the editorial publication and its grants | Content gains reports (`reports`). The relay hands the session's editorial publication; it is not a new package |
| `khipu/agent-access/v1` | `persons_notes`, its default (off), its file and its route | `v2` adds the other switches and reads a `v1` file as it is |
| `khipu-mcp` | Its rules: exact preparations, a digest, one send, no retry, attribution by `X-Khipu-Agent` | New tools for pools and sessions; its envelope reads the owner's switches instead of a fixed list |

## Two things settled by reading the code

- **A circuit can move between files.** A circuit offers moves between sources as `switch_source`
  candidates with fixed arguments (`source_key`, `source_kind`), and Oída's deciders choose among
  them without knowing what kind of source they name: its circuit context takes any source key.
  Khipu today builds those candidates for radio stations (and for Library items in a plain loop),
  and executes them in `SituatedLoop.select_next`. Moving between the files of a pool is a third
  kind of candidate built the same way, with the file's index entry and digest, and a third branch
  in the same function. Oída needs no change for it.
- **An agent's report is kept by Khipu, not by the inscription work.** Oída's inscriptions keep
  texts a provider made from a source, scoped to the workspace or to a workflow Oída assigns, and
  they refuse an identity a caller supplies. They have no way to keep a text an agent wrote and
  tie it to a session. The report is therefore its own small record in the workspace
  (`khipu/session-report/v1`), beside the session it speaks of.
