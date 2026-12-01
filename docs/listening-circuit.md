# Listening circuits

A situated loop that routes its moves (`decision.enabled`) may also run a **circuit**, set in its
policy as `circuit`. A circuit turns the loop into a recursive swarm over live stations:

- it listens generally;
- reads what it heard;
- relistens the same fragment through a focused ear and a corrective ear;
- sounds a response and listens to it in turn;
- moves to a new fragment or another station;
- records every move it made, and remembers the run as it goes.

It changes nothing in a loop that does not set it.

## The policy

```json
"circuit": {
  "enabled": true,
  "stations": ["somafm_dronezone", "somafm_defcon", "..."],
  "dwell_min": 2, "dwell_max": 4, "cooldown": 6,
  "pattern": "least_recent",
  "max_depth": 2, "sounding": true,
  "frame": null,
  "allow_speech_content": false
}
```

**Stations.** A circuit over radio uses the listed stations. Every one must be a capture source
Oída has registered; Khipu refuses the others as it does for any radio listening.

**Steps and sessions.** One loop runs as many steps as its policy allows (`rules.max_steps`, and
the decision's own limit, at most 64); until 13 November 2026 it never ran more than twelve. A
circuit that names `session_windows` (up to 5,000) is a **session**: when a loop reaches its step
bound, the next loop starts from the record and source the last one ended on, under the same run
memory. A session's windows are the windows heard for the first time: the run memory counts
every listening (a re-listening and a sounding heard back too, which is what dwell and cooldown
are counted in), and the session subtracts those (`memory.live_windows`; the session's view
gives both, `windows` and `listenings`). The session ends when its windows are heard, when
`session_hours` (up to 72) have passed, or when a loop ends for a reason of its own. Each loop is
its own chain, so no chain grows with the session; the last chain's view names the session and
its chains (`session`). A run's own limits (200 operations, four hours) still bound a session
started from a run.

**A station that fails.** When a live station cannot be captured, the station is cooled for the
circuit's `cooldown` (at least one window), the circuit goes back to where it was, and the next
decision is offered the other stations. The failed move and the chain say so
(`station_cooled`, `circuit.station_failures`). `max_failures` (3 by default) failures in a row
end the loop as its error. A stop, a bound or a deadline is not a station's failure.

**Dwell, cooldown, pattern.**
- Dwell is how many windows a stay may last: below `dwell_min` the decider prefers to stay, and at
  `dwell_max` it must move.
- Cooldown is how many windows pass before a station may be heard again.
- Pattern orders the next stations:
  - `least_recent`: never heard first, then the longest unheard;
  - `round_robin`: the listed order;
  - `novelty`: the station that may still say something new. Never heard first; then the one
    whose accounts repeat least (the share of its windows whose account repeated the one before,
    or was declined); then the one the router was least sure how to hear; then the fewest windows;
  - `daylight`: stations where it is day first (07:00 to 19:00 local, by the source registry's
    time zones), then those whose zone is not known, then those where it is night; within each,
    never heard first and then the longest unheard.

**What a listening came to.** After each listening the circuit notes whether Oída declined the
account (its check found the caption unreadable) and whether the account repeats the station's
last one, compared by digest. The run memory counts both for the station, and the next decision
is told. The decider is also told how often this run made each offered move (`used`), when the
Oída in use reads the counts (its listening options name `circuit_context`).

  Cooling stations come last.
- These rules bound the decider and never replace it.

**Depth.** Listen, sound, then listen to what was sounded is depth 1; `max_depth` bounds the
recursion. `sounding: false` keeps the circuit from generating.

**Frame and speech.** `frame` is an optional AKOÚŌ command that frames the task (open microphones
could use `/field`). It adds that command's full weight to the router, so leave it unset to let
the account alone choose the ear: music heard calls the musical ear, a soundscape the
ecological one. Speech-content routes (the voice preset, transcription) are offered to the decider only
with `allow_speech_content`.

## The decider

A circuit defaults to Oída's `akouo` decision provider (Oída 0.15).
- It reads the retained account through AKOÚŌ's router and Khipu's circuit context, and orders the
  offered moves: move on when the station rule says so or the account is declined, undetermined
  or repeated; otherwise focus, then correct, then sound, then move on.
- A reasoning provider may be chosen instead, with `akouo` as its fallback; it chooses among the
  same offered moves.
- The decider never invents a move: Khipu offers each one with fixed arguments, and refuses a
  decision that changes any of them. That includes the generator, its purpose and duration, and
  the kind of source.

## The moves a circuit offers

- **Re-listening.** The same retained excerpt, with the route presets, modes and models Oída
  advertises, as before. A live window has no retained excerpt, so it is heard again only
  while it is **held** (see "A held window").
- **New fragment.** A new window of the current station (`switch_source` to that same station; the record calls it `new_fragment`).
- **Another station.** Up to three, in the pattern's order (`switch_source`).
- **Sounding.** One per purpose, `generate_music` and `generate_sfx`. Each uses the smallest
  available generator GERM's catalogue names for that purpose: Stable Audio 3 Small Music or
  Small SFX (GERM 0.8). Its duration is the one GERM recommends. The circuit listens to what it
  sounded.

## A held window

A live station is captured temporarily and its audio deleted, so a second listening would hear
other audio. Where the terms allow temporary recording, the circuit asks Oída to hold each
window it hears (a *window lease*): Oída keeps exactly the input it listened to, in its own
local custody, and answers the lease's id, its digest and its expiry. Khipu names the window;
Oída holds it.

- **Who may be held.** Both must allow it: the source registry's reading of the station's terms
  (`temporary_recording`), and Oída's capture source for the station, which declares a `lease`
  when the workspace's capture manifest is generated with `--leases`. A station whose terms have
  not been read, or do not allow recording, is never held, and the chain says why
  (`circuit.not_leased`).
- **Heard again.** While a window is held, the circuit is offered its re-listenings. Each one
  names the lease and the digest; Oída listens to the file it holds, captures nothing, and the
  new record is of the same window. The whole window is heard; a part of it is not offered.
- **Ending.** The lease ends when the circuit moves to a new window, when the loop ends or
  stops, and in any case at the loop's own deadline, never more than thirty minutes after the
  capture. Each ending deletes the audio in Oída. The chain keeps the receipt
  (`circuit.lease_receipts`: the lease, its digest, the records that heard it, when it was
  deleted and why), and the move that ended it carries it too (`lease_released`).
- **The run's first window** is held as well when the run starts a circuit over a station.

## What is recorded

**On the record.** Every executed move is declared with the listening it produces
(`earworm/listening-circuit/v1`), and Oída writes it on that record as
`extensions.earworm_listening_circuit`. The declaration holds:
- the move;
- every candidate offered and the one chosen;
- the decider and its decision reference;
- the router's route and confidence, the reasoning and the alternative reading;
- the layer and depth;
- the remaining budgets and the station rule.

**In the run's memory.** The run's memory (`earworm/run-memory/v1`) is folded after each listening
and kept in Akousmata, compare-and-set (`PUT /api/runs/{session}/memory`). For each source it
holds:
- visits and dwell;
- the window it was last heard (for the cooldown);
- the kinds and modes it was heard as;
- soundings and its last route.

The next decision reads it; Akousmata's Runs view draws it. If Akousmata cannot be reached the
memory keeps folding and the chain says it is unsynced. After a write that was refused, or whose
answer did not arrive, the memory reads the stored revision back: a write that had landed is
recognised, and a store found ahead is the one the next write builds on.

**On the chain.** The chain carries the circuit's rules, the memory's state and, on every move,
its layer, depth, primary ear, confidence, decider, reasoning and alternative reading. A move
that listened also says what the listening took (`listening`: the whole call in milliseconds,
and Oída's own total and generation where its receipt names them); the Station's listening
events carry the same numbers.

**A new window is heard as the session began.** Every loop of a session first hears a new
window with the preset, the mode and the model its first window was heard with, whatever the
last loop ended on (until 14 November 2026 a loop that followed one ending on a re-listening
heard its new windows through that re-listening's preset).

**A stop.** A run asked to stop between a circuit's moves ends its loop as stopped ("Stopped with
its run"), releases the held window, and the run itself is stopped, not failed.

## A score

A circuit can be set by a score, as a radio supervisor's sessions are: a `LISTENING.md` whose words
say what the circuit attends to (the orientation) and whose one fenced block,
`khipu-circuit-v1`, names the stations, how each window is first heard, the station rules, the
bounds and the decider (`khipu/circuit-score/v1`, `src/khipu/circuit_score.py`).

```sh
python scripts/circuit_score.py scores/proposed/open-microphones-circuit/LISTENING.md            # digests
python scripts/circuit_score.py scores/proposed/open-microphones-circuit/LISTENING.md --options  # the run it sets
```

- **Three digests:** the whole file, the orientation, and the policy (the validated block with
  every default written out, so the same policy has one digest however it is written).
- **The orientation says how to attend, and nothing about the session.** Where a score's
  orientation is given to the listening model, a model can give it back as an account: a score
  that named its five microphones and its forty windows was answered with "five open
  microphones … the recording lasts for 40 minutes" for a window of hum. The stations, the
  length and the design are the block's.
- **Sources by purpose.** A score for `publication` takes only sources the registry admits and
  whose terms allow their accounts to be published; a `local` score takes any source whose terms
  do not refuse analysis. A score over any other station is refused with the reason.
- **On the chain.** The run options a score sets carry its title, purpose and digests in the
  circuit's rules (`circuit.score`), so every chain says which score set it.
- **A memory rest** (`memory_rest`: `max_swap_mb`, `max_pressure_level`, `give_up_minutes`, the
  loom's own fields) is for a session the loom's supervisor drives: it reads the rest from the
  score and starts no listening while the computer's memory is above it. Khipu does not act on
  it. A score that names none keeps the digest it had before the field existed.
- **Adoption** is the operator's act, by the policy digest. The script starts nothing and adopts
  nothing. `scores/proposed/open-microphones-circuit` is proposed, not adopted.

## In Khipu's pages

Since 13 November 2026 a circuit is configured, started, followed and read back in Khipu itself.

- **Stack › Routing, the Circuit group.** It sets the circuit new runs carry (`options.circuit`,
  shared with Quick Setup like the decision settings): the stations, the pattern, dwell,
  cooldown, depth, failures in a row, a session's windows and hours, soundings and speech
  content. The station table comes from `GET /api/owner/control/circuit/stations`
  (`khipu/circuit-stations/v1`): each station's tier and state in the source registry, whether
  Oída has a consented capture source for it in this workspace, and whether a window of it may
  be held (the terms allow a recording and Oída's capture source declares a lease). A station
  whose terms refuse analysis cannot be chosen. The decider is the one Decision routing names.
  *Load a circuit score…* sends a LISTENING.md to `POST /api/owner/control/circuit/score`, which
  answers the run it sets (source, router, circuit with the score's digests); nothing starts.
- **What the circuit will do.** The plan preview carries `circuit`
  (`khipu/circuit-readiness/v1`): `cannot` says why it would not run as a circuit (decision
  routing off, no station, a station the terms refuse, no capturable station, the router not
  allowed to switch sources, autonomy or continuation off in the situated rules), `will_not`
  what part of it will not happen (no held window for a station, no sounding, one step, a first
  source that is not one of its stations). The Circuit group and Stack › Loop show it; Loop shows
  it for the loop's own material.
- **History.** A chain a circuit shaped shows its moves (`GET
  /api/owner/reasoning/chains/{id}/circuit`, `khipu/circuit-chain/v1`): each move's layer, ear,
  confidence, decider, station, reasoning and alternative reading, whether its window was held,
  the held windows and their deletion, the stations it cooled, and how the loop or the session
  ended. The run memory is read from Akousmata (`GET /api/owner/memory/runs/{session}`); on this
  Mac a link opens it in Akousmata's own Runs view.
- **Station.** The projection adds `listening.circuit_move`, `signal.station_cooled` and
  `listening.window_released` (see the [Station contracts](contracts/station/README.md)); the log
  has a line for each, and a new window names its station as the source in use. No reasoning,
  reading, error or lease id enters an event.
- **Observatory.** The stations a circuit heard anew are signal marks tied to the records heard
  there; a circuit's soundings and moves carry their marks, and a move's inspector shows its
  layer, ear, confidence, decider and alternative reading. These marks reach the Station's map as
  graph facts.

`scripts/circuit_browser_checks.mjs --score <LISTENING.md>` checks the group, the score loading
and Loop in headless Chrome; with `--run` it also starts the circuit from the run bar in the active
workspace and reads it back in History, the Station's timeline and the Observatory.

## What a circuit does not do

- It never conditions a generation on broadcast audio: a sounding is text-to-audio from the account.
- It does not publish a generated sound.
- It does not transcribe without `allow_speech_content`.
- It does not change a loop without a `circuit` block.
- It never holds a window of a station whose terms do not allow temporary recording, and it
  never keeps a held window past the circuit.
