# Sessions

**Status:** sessions, with a fixed rotation or recursive, are **implemented and unit-tested**
(1 December 2026), on stub owners; not qualified at runtime. Recursion is described in
[decisions](../decisions/README.md) and the line in [the line](../line/README.md). Orders in plain
words, the report, and a session's place in the Station and [the relay](../relay/README.md)
are implemented and unit-tested as well. Part of
[Khipu - Centaur Listening System](../../listening-system.md). Module: `src/khipu/sessions.py`.

## What this version does

- **Each window is one run of Control.** The run names its session in `request_origin.session`,
  so every listening is in History, Monitor and the Station like any other. The preset says how a
  window is heard; the session turns its reasoning, decision routing, circuit and generation off,
  so a run never hears more than its window, and the preview says so (`will_not`). With recursion
  on, the decisions between windows are the session's own, asked of Oída's decision routing (see
  [decisions](../decisions/README.md)); the session keeps its memory (`memory`: visits, dwell,
  the window each source was last heard, the modes it was heard as) in its own record.
- **The preview's rate** is held to at least a window's length per listening of a live source
  and five seconds per listening of a file, and a session bounded by sounds is estimated by them.
- **The rotation.** The turns are each station, then the pools' files, then each input, in the
  listed order (or shuffled once by `rotation.seed`). A station stays `stay_seconds` of wall
  clock (at least one window); a file stays until it is heard as `hearing.file` says; an input
  stays one window. With one kind of source the session keeps to it. A **sound** is a stay at a
  station, a file heard as asked, or one window of an input.
- **Started at once, while the line is not built:** `POST /api/owner/sessions/start` with the
  order and the preview's digest starts it when Khipu is free and refuses it (409) when anything
  else runs. A running session holds Control, as a program does, and counts as active work, so
  the agenda and the queue wait for it.
- **Failures.** A file that cannot be heard is skipped and said. A station or an input that fails
  three times in a row is dropped for the session and said in the brief; when no source is left,
  the session ends `sources_failed`.
- **An end is `failed`** when something not foreseen stops it; its reason is kept, as for every
  other end.
- **Without a measured basis,** the preview assumes a listening takes its window and 30 seconds
  more, and says that it is an assumption; disk is estimated from this workspace's bytes per run
  so far (4 MiB a listening when there is none).
- **The ceilings** are `GET`/`PUT /api/owner/sessions/ceilings` (`khipu/session-ceilings/v1`:
  `session_hours` 24, `disk_floor_gib` 10, `memory_give_up_minutes` 30), the owner's only.
- **An agent** (`X-Khipu-Agent`) may prepare and start a session within the owner's switches of
  [agent access](../agent-access/README.md) (sources, deciders, the hours it listens on its own
  word, reports), stop or continue only its own, and never close one or set the ceilings. An
  open session it starts on its own word ends at those hours (`end: ceiling`), and a stop it
  makes is recorded as the agent's.

A **session** is every long listening: over radio stations, the files of pools and the computer's
inputs, in any mix, for a time, a number of sounds, or until it is stopped. It is made of runs, so
a run's bounds (a window of at most 60 seconds, a run of at most four hours and 200 operations)
bound each part, not the session. It enters the [line](../line/README.md) like any order.

## `khipu/session-order/v1`

What a person, the desk's form, the phone or an agent asks for. It is validated whole, previewed,
digested and admitted the same way whoever gives it.

```json
{
  "contract": "khipu/session-order/v1",
  "title": "Three hours of the field folder",
  "workspace": "ws_…",
  "sources": {
    "radio": {"stations": ["dublab", "somafm_dronezone"]},
    "pools": [{"pool": "field", "folders": ["f_3b1c…"]}],
    "inputs": [{"input": "default", "kind": "microphone"}]
  },
  "selection": {"mode": "all", "count": null, "order": "listed", "seed": null, "when_done": "end"},
  "hearing": {
    "file": {"mode": "whole"},
    "station": {"stay_seconds": 300},
    "input": {"seconds": 20}
  },
  "timing": {"form": "bounded", "hours": 3, "sounds": null, "pulse": null},
  "rotation": {"order": "listed"},
  "recursion": {"enabled": false},
  "listening": {"preset": "moss-general"},
  "relay": "settings",
  "background": false
}
```

### Sources

- **`radio.stations`**: stations of the source registry that Oída has a consented capture source
  for in this workspace, as circuits require today. A station whose terms refuse analysis is
  refused.
- **`pools`**: a pool, or named folders of it, by id. `{"pool": "remote"}` names what the phone
  sent.
- **`inputs`**: the computer's audio inputs, through Oída's input ring: `kind` `microphone` (an
  input device; `default` is the system's) or `system_output`. A window of an input is at most
  20 seconds, as today. An input is offered to an agent's session only when the owner's switch
  allows it ([agent access](../agent-access/README.md)).
- At least one source. A source that cannot be heard when the session starts (an empty folder, a
  station that cannot be captured) is named in the preview; the session starts if another can.

### Which sounds, and how each is heard

- **`selection`** (for files): `mode` `all` (every file of the named pools and folders), `count`
  (so many; `count` 1 to 1,000) or `endless` (keep choosing). `order` `listed`, `seeded` (with
  `seed`), or `decider` (recursion on only: the decider chooses each next file among the offered
  ones). `when_done` `end` or `again` (start the list over) when every file was heard.
- **`hearing.file.mode`**: `whole` (window after window, 60 seconds each at most, to the file's
  end), `first` (its first window) or `windows` with `count` (so many consecutive windows from
  the start).
- **`hearing.station.stay_seconds`**: how long a station is heard before the rotation moves on, in
  consecutive windows. With recursion on, the station rules (dwell, cooldown, pattern) decide
  instead, as in a circuit.
- **`hearing.input.seconds`**: the length of one window of an input (1 to 20).
- **`listening.preset`**: how a window is heard (route preset, mode, model), from a saved preset.
  A session hears every new sound with it, whatever a re-listening used last.

### Timing, said at the start

| `form` | What it means | Fields |
|---|---|---|
| `open` | Runs until it is stopped or reaches the ceiling | none |
| `bounded` | Ends after so many hours, or so many sounds heard, whichever comes first | `hours` (up to the ceiling), `sounds` |
| `pulsed` | A listening of a stated length every so often, for a stated span or until the ceiling | `pulse: {"listen_seconds": 60, "every_seconds": 900}`, `hours` |

- **The ceilings are settings, and only ceilings** (`khipu/session-ceilings/v1`): 24 hours for any
  session, 3 hours for a session an agent starts on its own word (see agent access). A session
  longer than its ceiling is refused at the preview with the ceiling named.
- **Hours are wall clock** from the start, including time the session yielded to other items. The
  session reports both: how long it ran and how long it listened.
- **Between two pulses** the line is free: what waits is heard then.

### Rotation, with recursion off

`rotation.order` `listed` or `seeded`: the sources are taken in turn. A station stays
`stay_seconds`; a file stays until it is heard as `hearing.file` says; an input stays one window,
or one pulse. Example, "an hour of radio, a new station every five minutes, a listening every
minute":

```json
{"sources": {"radio": {"stations": ["a", "b", "c"]}},
 "hearing": {"station": {"stay_seconds": 300}},
 "timing": {"form": "pulsed", "hours": 1, "pulse": {"listen_seconds": 20, "every_seconds": 60}},
 "recursion": {"enabled": false}}
```

### Recursion

```json
"recursion": {"enabled": true, "context": "session", "decider": "akouo", "rules": {"dwell_min": 2, "dwell_max": 4, "cooldown": 6, "pattern": "novelty"}}
```

- **Off:** Khipu follows the order. No model decides. Every listening's record says
  `decider: fixed` and the rotation that placed it.
- **On:** after each listening the decider chooses among the moves Khipu offers, with fixed
  arguments, as circuits do: hear the same again, hear it through another mode, hear a new
  window, move to another source; for files also the next file, a file not yet heard, a file
  acoustically near and a file that contrasts. See [decisions](../decisions/README.md).
- **`context`**: `session` (this session's run memory, as a circuit's), `{"session": "ses_…"}`
  (this session's memory plus another session's in the same workspace, read only) or `workspace`
  (this session's memory plus the workspace's akousmata, through acoustic retrieval). A person's
  notes are not part of any context unless the owner's switch allows it.
- **Default:** on, with context `session` and decider `akouo`, for an `open` session over radio;
  off for every other order. The form shows the default and the person may change it.
- **`decider`**: `akouo` (AKOÚŌ's router, the floor), `local_planner` (once admitted in this
  workspace), or `provider:<id>` (an enabled reasoning provider). Every decider falls back to
  `akouo`, and the record says when it did.

### Other fields

- **`workspace`**: the workspace the session is for. It must be the open one to start; otherwise
  it waits in the line and says so. A session never changes workspace.
- **`relay`**: `settings` (hand what the relay's settings say when it closes) or `private`
  (hand nothing).
- **`background`**: `true` only for an `open` session. It is the line's background: it listens
  while nothing waits and yields at the next boundary when something enters. One at a time.
- **`origin`** is written by Khipu, never taken from the caller: ingress, device label, agent,
  and, for an order made from a sentence, `proposed_by: "local_planner"`.

## The preview

`POST /api/owner/sessions/preview` answers, and starts nothing:

```json
{
  "digest": "sha256:…",
  "workspace": {"id": "ws_…", "slug": "home", "open": true},
  "sources": {"heard": ["…"], "cannot": [{"source": "somafm_x", "reason": "No consented capture source in this workspace"}]},
  "expect": {"listenings_per_hour": 41, "basis": "median of the last 50 listenings with this preset", "disk_bytes": 1850000000, "free_bytes": 92000000000},
  "ceiling": {"hours": 24, "applies": "session"},
  "will_not": ["No window of somafm_x can be held: its terms do not allow a recording"],
  "decider": {"kind": "fixed"}
}
```

- **Listenings per hour** come from measured timings of the same preset in this workspace; with
  none, the preview says the estimate is unknown.
- **Disk** is the estimate for the whole session (records, traces and retained excerpts). A session
  whose estimate leaves less than the configured floor of free space (10 GiB by default) is
  refused at the preview with both numbers.
- The digest covers the validated order with every default written out. The start sends that
  digest and the order, and a different digest is refused.

## `khipu/session/v1`

```json
{
  "contract": "khipu/session/v1",
  "id": "ses_7f3a…",
  "order_digest": "sha256:…",
  "workspace": "ws_…",
  "state": "listening",
  "started_at": "…", "ended_at": null, "end": null,
  "ran_seconds": 5412, "listened_seconds": 4310, "yielded_seconds": 602,
  "sounds": 37, "windows": 212,
  "current": {"source": "folder:9e2…", "label": "rain-roof.wav", "window": 4, "of": 11},
  "runs": ["…"],
  "memory": {"session_id": "ses_7f3a…", "revision": 212, "unsynced": false},
  "report": null
}
```

- **States:** `waiting` (in the line), `listening`, `yielded` (an item of the line is being heard;
  the session resumes after it), `resting` (between pulses), `interrupted` (found active after a
  restart), `ended`.
- **`end`** is always one of: `heard_all`, `sounds_heard`, `time_passed`, `ceiling`, `stopped`,
  `sources_failed` (every source failed, with each reason), `disk` (free space fell below the
  floor), `memory` (the computer's memory stayed above its limit; see below), `closed` (closed by
  its owner after an interruption), `failed` (stopped by something not foreseen, with its reason).
- **Runs:** the session starts one run at a time, each naming the session in its
  `request_origin.session`. With recursion on (a later version) a run may hear several windows
  under the circuit's rules, a new run starts when one reaches its own bounds, and the session's
  run memory (`earworm/run-memory/v1`, kept in Akousmata compare-and-set) goes on across runs,
  yields and restarts. With recursion off there is no run memory: the session's own record says
  what it heard.
- **A restart** finds a session `listening` or `yielded` and marks it `interrupted`. It is never
  resumed by itself. Its owner (the person, or the agent that started it) continues it (a new
  item in the line that names the session) or closes it (`end: closed`). Nothing of it is lost:
  every run, record and the memory are as they were written.
- **Memory and disk** are read at the start and every hour. When free disk falls below the floor
  the session ends (`disk`). When the computer's memory stays above the limit for the configured
  minutes, the session rests (`resting`, with the reason) and ends (`memory`) if it does not come
  back under it; which one happened is said.
- **Routes:** `GET /api/owner/sessions`, `GET /api/owner/sessions/{id}`,
  `GET /api/owner/sessions/{id}/brief?since_mark=`, `POST /api/owner/sessions/preview`,
  `POST /api/owner/sessions/start`, `POST /api/owner/sessions/{id}/stop` (at the next boundary),
  `…/continue` and `…/close` (an interrupted session). When the line is built the order goes
  through it (`POST /api/owner/line` with `kind: "session"`).

## `khipu/session-brief/v1`

What an agent or a page reads to follow a session without reading every window. A few kilobytes,
no listening text.

```json
{
  "contract": "khipu/session-brief/v1",
  "session": "ses_7f3a…", "state": "listening", "mark": 9,
  "since_mark": 8,
  "elapsed_seconds": 5412, "remaining": {"seconds": 5388, "sounds": null},
  "heard": {"sounds": 37, "windows": 212, "by_source": [{"source": "pool:field", "sounds": 30}, {"source": "radio:dublab", "windows": 40}]},
  "moves": [{"at": "…", "move": "near_file", "to": "rain-roof.wav", "decider": "akouo", "reason": "…"}],
  "declined": 3, "repeated": 5, "failed": [{"source": "radio:somafm_x", "reason": "capture failed", "cooled": true}],
  "records": ["akm_…"],
  "computer": {"memory": "normal", "free_disk_bytes": 90100000000}
}
```

- **Marks.** The session writes a mark at each change of source, every quarter of an hour, and
  at its end. `GET /api/owner/sessions/{id}/brief?since_mark=8` answers what happened since mark 8.
  A follower reads at marks, a few times an hour, never every window.
- **`moves`** carry the decider's reason cut to 240 characters, the last 20 since the mark.
  Accounts are not in the brief: a follower opens the records it chooses by their ids, under their
  own disclosure.
- 16 KiB at most.

## `khipu/session-report/v1`

A text written about a session, kept with it. **Implemented and unit-tested** (1 December 2026):
`GET /api/owner/sessions/{id}/reports` and `PUT /api/owner/sessions/{id}/reports/{report}`, kept
in the workspace's `sessions.sqlite3`. The Station and the relay share final ones as content
`session_report`.

```json
{
  "contract": "khipu/session-report/v1",
  "id": "rep_…",
  "session": "ses_7f3a…",
  "authors": [{"kind": "agent", "label": "listener"}],
  "responds_to": null,
  "title": "What the field folder said in the rain",
  "text": "…",
  "format": "markdown",
  "cites": ["akm_…", "akm_…"],
  "state": "final",
  "revision": 2,
  "written_at": "…",
  "basis": {
    "sources": ["…"], "windows": 14, "preset": "whole", "route_preset": "basic",
    "model": "…", "decider": "fixed", "session_state": "ended"
  },
  "sha256": "…",
  "earlier": ["…"]
}
```

- **The basis is Khipu's,** written beside the text on every revision from the session itself:
  the sources heard, the windows, the listening preset, its route preset and model, the decider
  (`fixed` with recursion off) and the session's state when the report was written. Whatever the
  text says, the basis says what sounded and through what. `earlier` keeps the digest of each
  earlier revision; the newest is the report.

- **Free text** (Markdown, 64 KiB at most). It may relate, dwell and single things out. It always
  says what sounded, through which sources and models, and what stays unknown; Khipu checks that
  every record it `cites` belongs to the session.
- **Authors:** `agent` with its label, or `person`. A text by two agents names both. A response
  (an agent reading another's report) is its own report with `responds_to`.
- **Writing:** `PUT /api/owner/sessions/{id}/reports/{report}` with `expected_revision` (0 for a
  new one); ids are `rep_` and 4 to 40 lowercase letters, digits or hyphens. Only one of a
  report's authors writes or revises it. An agent writes only reports whose authors include
  itself, names no person as an author (a person writes their own, or answers with
  `responds_to`), and writes none when the owner's switch `reports` is off. `draft` reports are
  their authors' and the owner's; `final` ones are read by every agent of the workspace and are
  the session's `report`. The Station and the relay share final ones as their settings say
  (content `reports`; a person's report also needs `persons_notes`).
- A report is not a listening and is never read as one: it adds no claim to any record.

## Orders in plain words

**Status:** the route, the validation, saved orders and the "proposed by" mark are
**implemented and unit-tested** (1 December 2026), with the planner's answers doubled; the local
planner has not read a real sentence yet. The desk's and the phone's forms are built with the
Sessions page and the phone's Session tab. Module: `src/khipu/direction.py`; Oída's route:
`POST /reasoning/workspace/direction` (`oida/direction_tools.py`, local planner only, fixed
instructions, the sentence and Khipu's names treated as data).

- **What is checked.** The planner's order is completed only where the form would fill it (a
  title from the sentence, the first run preset), each completion said in `assumed`; every id is
  checked against the catalogue (`No pool here is called …`); then the order is validated as any
  session order. An order that fails answers `valid: false` with its problems and is shown as the
  planner wrote it; it has no digest and cannot be sent.
- **Confirming.** The form sends the order with `proposed: {"by": "local_planner",
  "sentence_sha256"}` to the line or to `POST /api/owner/sessions/start`; the session's origin
  says `proposed_by` and its runs start as `model_proposed_admitted`.
- **Saved orders** (`khipu/session-preset/v1`): `GET /api/owner/sessions/presets`,
  `PUT …/presets/{id}` (`name`, `order`, `expected_revision`), `DELETE …/presets/{id}`; validated
  when saved; the owner's.
- **The examples** are `src/khipu/direction_examples.json`; `scripts/direction_examples.py` sends
  them to a running Khipu and compares the planner's orders with them.

`khipu/direction/v1`. A sentence, in Spanish or English, becomes a session order through the local
planner, and is shown before anything starts.

```json
{"sentence": "escucha 10 audios de la pool field y elige tú", "workspace": "ws_…"}
```

answers:

```json
{
  "contract": "khipu/direction/v1",
  "order": {"contract": "khipu/session-order/v1", "sources": {"pools": [{"pool": "field"}]}, "selection": {"mode": "count", "count": 10, "order": "decider"}, "recursion": {"enabled": true, "context": "session", "decider": "akouo"}, "…": "…"},
  "unplaced": [],
  "assumed": ["Each file is heard whole", "The session ends after the tenth file"],
  "planner": {"provider": "local_planner", "model": "…", "digest": "sha256:…"}
}
```

- **The planner fills the order and nothing else.** It is given the sentence, the names of the
  workspace's pools, folders and stations, the schema and these examples. It is never given a
  record, a note or an account.
- **Nothing starts from it.** The answer goes to the form, where the person reads the order, sees
  what was not placed and what was assumed, and changes or confirms it. Confirming sends it to the
  line like any order, recorded as proposed by a model and admitted by its owner.
- **Local only.** Only the local planner reads sentences. An order that is not valid is answered
  with what is wrong, never repaired by guessing.
- `POST /api/owner/direction` (owner routes; the phone page and the desk). An agent writes the
  typed order itself and does not use this route.

The examples the planner is held to, each with the order a person would write by hand:

| Sentence | Order |
|---|---|
| escucha todos los audios en la carpeta x | pools x, selection all listed, file whole, bounded by sounds, recursion off |
| escucha todo lo que hay en la pool | the whole pool, selection all listed, file whole, recursion off |
| escucha 10 audios de la pool | the pool, selection count 10, order decider, recursion on |
| escucha estaciones de radio durante 1 hora y cambia de estación cada 5 minutos | stations, bounded 1 hour, stay 300 seconds, recursion off |
| escucha durante 3 horas los audios de la carpeta x | folder x, bounded 3 hours, selection all, when done again |
| escucha 24 horas la estación x y la y, además de la carpeta z | stations x and y and folder z, bounded 24 hours, rotation listed |
| listen to the microphone for a minute every quarter of an hour, all night | input microphone, pulsed 60 every 900, bounded 10 hours |
| keep listening to the radio on your own | stations, open, background, recursion on |

## What a session does not do

- It never changes workspace, and never starts from a sentence.
- It never hears two things at once.
- It never resumes by itself after a restart.
- It never passes its ceiling, its disk floor or a station's terms.
