# Recursion and deciders

**Status:** recursion in sessions, the decision record, the person's mark, the export, the
exercises and the planner's admission are **implemented and unit-tested** (1 December 2026), on
stub owners; not qualified at runtime. Part of
[Khipu - Centaur Listening System](../../listening-system.md). It builds on
[listening circuits](../../listening-circuit.md), whose rules stay. Modules:
`src/khipu/recursion.py`, the decision step in `src/khipu/sessions.py`,
`src/khipu/decision_exercises.py` and `decision_exercises.json`,
`scripts/decision_exercises.py`.

## How this version decides

- **A decision point** is the end of every window of a station or an input, and the end of a
  file (never inside a file heard whole). Khipu builds the offered moves, sends one routing job
  to Oída (`POST /reasoning/workspace/routing/jobs`, the `RoutingRequest` Oída validates) naming
  the session's provider (`akouo`; `rules`; `local_ecology`, which is the local planner;
  or `provider:<id>`), reads it within 120 seconds, and checks that the answer names an offered
  candidate with its arguments unchanged.
- **Fallbacks.** A decider that fails, does not answer or answers outside the offered moves is
  tried no more for that decision: `akouo` decides, with `fallback_from` on the record. If Oída
  cannot decide at all, the fixed rotation does (the record's decider is `fixed`), and the
  session goes on.
- **The decider's context** names the current source as the moves name it (the station, the
  file reference, the input), with the station rules' state (`must_move`, `prefer_stay`) from the
  session's memory, the modes this source was already heard as, and up to eight records to
  compare with: this session's, the other session's, or, with `context: "workspace"`, those
  acoustic retrieval relates to this listening, leaving out a person's accounts unless the owner's
  switch allows them.
- **"Near" and "contrast" reach heard files only.** Akousmata's acoustic retrieval knows records,
  so a file of the pool that was never heard has no acoustic profile; near and contrast offer the
  heard files of this session related to what was just heard (the nearest and the least near of
  the shortlist). A file not yet heard is offered as `unheard`.
- **Not offered in a session:** a re-listening of a live window (a session keeps none), a
  sounding (generation is off in sessions), and stop (a session ends by its own bounds or its
  owner). Each decision record lists what was not offered and why.
- **Admitting the local planner** (`PUT /api/owner/decisions/admissions/local_planner` with
  `result_sha256`) needs a stored, passing result of the exercises for `local_ecology`; the
  results are stored by `POST /api/owner/decisions/exercises/results`, which grades the raw
  answers itself.

### The exercises, run 1 December 2026

`scripts/decision_exercises.py` runs the set in Oída's own environment against the deciders that
need no model (set `sha256` `84199dc2…`):

| Decider | Expected | Allowed | Forbidden | Invalid | Passed |
|---|---|---|---|---|---|
| `akouo` | 10 | 0 | 0 | 0 | yes |
| `rules` | 2 | 2 | 6 | 0 | no: its rubric re-listens whenever it can and reads neither the station rule nor the reading |

The local planner (`local_ecology`) needs its gateway, that is the model, loaded; it has not been
run against the set.

With recursion on, what a session heard is the input of its next move. A decider chooses among
the moves Khipu offers; it never invents one.

## The deciders, in order of trust

| Decider | What it is | When a session may use it |
|---|---|---|
| `fixed` | No decider: the order's rotation | Recursion off. The record says so |
| `akouo` | AKOÚŌ's router with the session's context (Oída's decision provider) | Always. It is the floor every other falls back to |
| `local_planner` | The local planner model the stack supervises | Once the owner admits it in this workspace, after it has passed the decision exercises (below); the admission names the exercise result's digest |
| `provider:<id>` | An enabled reasoning provider, such as an external typed decision model | When the owner enabled it in Oída and, for an external one, allowed text to leave the computer |

A decider that does not answer within its deadline, answers outside the offered moves or changes
a move's arguments is refused for that decision, `akouo` decides instead, and the record says
`fallback_from`.

## The moves offered

As in a circuit, each move is a candidate with fixed arguments:

| Move | Action | For |
|---|---|---|
| Hear the same again, through another mode, preset or model | `relisten`, `analyze` | a retained excerpt, a held window of a station, a file |
| A new window of the same source | `switch_source` to the same key (`new_fragment`) | a station, an input, a file not yet heard to its end |
| Another station | `switch_source`, `source_kind: "radio"` | stations, in the pattern's order, cooling ones last |
| The next file | `switch_source`, `source_kind: "file"`, `pick: "next"` | the selection's order |
| A file not yet heard | `pick: "unheard"` | files this session has not heard |
| A file near this one | `pick: "near"` | acoustic retrieval's related results among the session's files |
| A file that contrasts | `pick: "contrast"` | acoustic retrieval's contrasting results among the session's files |
| A sounding | `generate` | only when generation is allowed for the session |
| Stop | `stop` | always |

- File candidates name the file's `folder:<id>` or `arrival:<id>` reference and its digest; at
  most three files are offered per kind, so a decider sees a short list.
- "So many sounds of the pool" with `order: "decider"` is this: each next file is a decision among
  these candidates, and the count ends the session.
- The station rules (dwell, cooldown, pattern) bound station moves as today. A file's rule is the
  order's `hearing.file`: a file heard whole is not left before its end unless the decider is
  offered `pick` moves at its boundaries, which `hearing.file.mode: "whole"` does not offer.

## `khipu/decision-record/v1`

Every decision, in every chain a session makes, is already declared with the listening it
produces (`earworm/listening-circuit/v1`): the move, every candidate offered and the one chosen,
the decider and its decision reference, the route, the reasoning and the alternative reading, the
layer, the depth and the remaining bounds. `khipu/decision-record/v1` is Khipu's read of it, one
object per decision, adding what a session knows:

```json
{
  "contract": "khipu/decision-record/v1",
  "id": "dec_…",
  "session": "ses_…", "chain": "…", "step": "…",
  "context": {"digest": "sha256:…", "source_key": "folder:9e2…", "layer": "general", "depth": 0, "declined": false, "repeated": true, "used": {"near_0": 2}},
  "offered": [{"id": "near_0", "move": "switch_source", "pick": "near", "label": "rain-roof.wav"}],
  "chosen": "near_0",
  "decider": {"kind": "router", "provider": "akouo", "model": null, "fallback_from": null},
  "overridden_by_rules": false,
  "reasoning": "…",
  "outcome": {"record": "akm_…", "account_sha256": "…", "declined": false, "repeated": false}
}
```

`outcome` is what the next listening came to: its record, a digest of its account, and whether
Oída declined it or it repeated the last. `GET /api/owner/sessions/{id}/decisions`.

## `khipu/decision-mark/v1`

A person's mark on a decision: it was right, or another candidate was better.

```json
{"contract": "khipu/decision-mark/v1", "decision": "dec_…", "mark": "would_choose", "candidate": "station_1", "by": "person", "at": "…"}
```

- `mark` is `kept` or `would_choose` (with one of the offered candidates). Nothing else: a person
  who wants to say more writes a note or a report.
- Only the owner marks, from the desk or the phone. `PUT /api/owner/decisions/{id}/mark`.

## `khipu/decision-export/v1`

The decisions of a workspace, one line each, for studying deciders and, later, for teaching a
model of our own to decide. Written to a local file the owner chooses; never sent anywhere.

```json
{"contract": "khipu/decision-export/v1", "decision": {"…": "a decision record"}, "context": {"…": "the context the decider received, as sent"}, "mark": null}
```

- **No audio.** Records and sounds appear by id and digest only.
- **No person's notes**, unless the owner's switch for a person's notes is on, and then each is
  marked as a person's words.
- **Accounts:** the account text of the listening a decision was about is included only when the
  owner asks for it in that export (`with_accounts`), because it is what a model would read; the
  file says which it holds.
- `POST /api/owner/decisions/export` with a session, a time range or the whole workspace; it
  answers the file's name, its digest and how many lines it holds.

## `khipu/decision-exercises/v1`

A fixed set of decision contexts with the moves a good decider makes and the ones it must not,
kept in Eval beside the listening exercises.

```json
{
  "contract": "khipu/decision-exercises/v1",
  "id": "station-rules-1",
  "context": {"…": "a decision context, as a decider receives it"},
  "expected": ["station_0", "station_1"],
  "forbidden": ["fragment"],
  "why": "The stay reached dwell_max: the station rule says move."
}
```

- The set covers: a station that must be left; a declined account; a repeated account; a stay
  below `dwell_min`; a file not yet heard to its end with `whole`; choosing among near and
  contrasting files; a candidate with changed arguments (must be refused by the host, so the
  exercise checks the decider did not produce one); speech content not allowed; a decision with
  no move but stop.
- A run of the set against a decider gives one result per exercise (expected, allowed,
  forbidden, invalid) and a digest of the set and of the result. A decider passes when it makes no
  forbidden or invalid choice and an expected one in most exercises; the threshold is stated with
  the set when it is first written.
- The local planner is admitted as a decider only by the owner, naming a passing result.

## What recursion does not do

- It never offers a move whose arguments the decider may change.
- It never reads a person's notes without the owner's switch.
- It never decides with recursion off.
- It never trains or tunes a model: it keeps the decisions in a form that allows it.
- It does not hide names from a decider. The moves and the context carry file names, station
  labels and input names as the session names them. A local decider keeps them on this computer;
  a decider from another provider (`provider:<id>`) receives them, and so does that provider.
  Admitting one in Oída, and for agents the switch `deciders.external`, is also a choice to send
  those names.

### Routes

| | |
|---|---|
| `GET /api/owner/sessions/{id}/decisions` | a session's decision records |
| `PUT /api/owner/decisions/{id}/mark` | `{mark, candidate}`: a person's mark (the owner's) |
| `POST /api/owner/decisions/export` | `{session?, with_accounts?}`: a local file in the workspace's `exports/`, its name, lines and digest |
| `POST /api/owner/decisions/exercises/results` | `{provider, model?, answers}`: graded by Khipu and kept by digest |
| `GET /api/owner/decisions/admissions`, `PUT …/admissions/local_planner` | the local planner's admission |
