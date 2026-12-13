# Changelog

## Unreleased

- Monitor and other owner responses with no routing dependencies no longer
  wait for a free worker to perform an empty disclosure check. Responses
  that depend on routing decisions still verify them with Oída before delivery.
- Session setup reads the same input device endpoint as Stack. Idle owner
  sockets are checked before reuse. If a peer closes during a read, that
  read can retry once on a fresh connection. Writes are never replayed.

- Sessions now recheck stop requests, remaining time and the disk floor during a
  critical-memory pause. A recovery refreshes the recorded memory state before
  any further listening.
- The operational feed is shared across Stack and Monitor. Quick Setup requests
  32 recent sounds and resolves an older saved GERM selection independently.
  History, Library, Now, Line and Remote support narrow displays and keyboard
  recovery. Unacknowledged takes retry only in their original workspace.
- The integrated local profile checks exact shared package bytes. The selected
  Oída and GERM capabilities expose specialist evidence, evaluation, bounded
  processing and provenance. Additional models and external routing remain opt-in.

- **The relay says what happened on the other side** (#16). A hand-off keeps the receiver's
  `woven` and `weave_reason`; the relay page shows "Handed, not woven" with the reason. Closed
  sessions are noticed by a cursor, an owner's "hand it again" during an attempt is kept, and a
  file over 64 MiB is refused before it is sent.
- **More fallbacks say why.** Transport, retention, the delivery worker, the Station feed and the
  benchmark log the class of an exception they catch, as direction, sessions, control and
  recursion do since 0.15.1; an operation that ends uncertain is a warning.
- **The test host is admitted only under test.** A running Khipu no longer accepts
  `Host: testserver`.
- **Writing stores open through one helper.** The inbox, discovery, programs, scheduling, the
  Station feed, arrivals and the benchmark's index, operations and imports open SQLite through
  `sqlite_util`, with its busy timeout and WAL, except the inbox and benchmark imports, which keep
  the rollback journal so secure deletion overwrites in place. Several connections opening a new
  store at once no longer fail with "database is locked": the switch to WAL, which SQLite may
  refuse at once while another connection writes, is tried again within the timeout.

## 0.15.1, 7 December 2026: the store libraries' fixes, quieter failures named, and checks on every pull request

Works with Oída 0.19.0 or later; Oída 0.20.0 carries the same store libraries. Bundled local
contracts updated to `akousma` 0.11.2 and `akousmata` 0.10.3; `akouo-contract` stays 0.13.2.

- **Store libraries.** akousma 0.11.2 and akousmata 0.10.3 are the wheels released from Earworm
  `akousma-v0.11.2` and Akousmata `v0.10.3`, byte-identical to theirs.
- **Failures that were swallowed are logged.** Direction, sessions, control and recursion log the
  class of an exception they catch and fall back from, at debug level, instead of passing silently.
- **Backend hardening.** The relay receiver validates its inputs, SQLite connections close and use
  URIs consistently, concurrent arrival staging has a byte cap, `line.elsewhere()` is cached by file stat per
  workspace, and the MCP server refuses a malformed `protocolVersion`.
- **Khipu Remote and Sources.** The phone recorder retries without a set bitrate when the browser refuses one,
  recovers from recorder errors and cleans up after a failed start; `RemotePage` and
  `SourcesPanel` are split into smaller modules with the same exports; hidden tabs do not poll.
- **Checks on every pull request.** Pull requests and pushes to `main` run the Python and web
  suites and the source boundary checks on Ubuntu. Three tests that could fail by timing or by the
  runner's FFmpeg build were fixed (the arrivals queue, the inscriptions panel, and a decoded
  arrival's WAV header). Seven superseded vendored wheels were removed, and the source archive no
  longer lists three files that do not exist.
- Unit-tested and checked in CI; this release was not run with a model, on a phone or with an agent
  host.

## 0.15.0, 2 December 2026: held live-window leases, backend hardening, and interface reliability

Needs Oída 0.19.0 or later for the full routing/residency alignment; bundled local contracts updated
to `akousma` 0.11.1, `akouo-contract` 0.13.2, and `akousmata` 0.10.2.

- **Held live-window leases for recursive radio sessions.** Recursive sessions over radio stations
  can now set `recursion.lease_seconds` (Off / 60 s / 120 s / 300 s) so a live station window stays
  held across moves without dropping or leaking its handle on pause, yield, or close. Session
  records beyond `MAX_MOVES` (500) now spill cleanly into a dedicated `session_records` child table.
- **Backend security, queue, and SQLite hardening.** Enforced loopback-only SSE (`change_stream`),
  tightened agent-access/MCP boundaries, fixed queue/line ordering and `request_id` filtering,
  hardened relay/arrivals/memory/owner-binding paths, added shared SQLite WAL/busy-timeout helpers,
  and offloaded blocking work off the FastAPI event loop.
- **Desk, Station, and Khipu Remote reliability.** Fixed Tailscale SSE retry loops without clearing
  live telemetry, preserved `/remote` across transient `/runtime.json` reconnects while keeping
  desktop fail-closed, added `Continue`/`Close`, `SessionCeilingsPanel`, lazy `SessionDecisions`,
  comma-decimal parsing, and saved-order management in Sessions, paused hidden-tab polling across
  Station and Benchmark views, added modal focus trapping in the Station memory map, and hardened
  Khipu Remote recording/upload cleanup, hash routing, and `DESIGN.md` token/manifest alignment.

## 0.14.0, 1 December 2026: lighter, faster, and audio decisions

Needs Oída 0.18.0 or later for audio decisions; everything else works with Oída 0.16.0 or later.

- **Audio decisions, switched by the owner.** Connections gains an Audio decisions panel: whether
  Oída's audio decision model answers, and its switches (on or off, ask every listening as evidence
  for recursion without changing its route, ask one listening in N). Agents cannot change them.

- **Lighter and faster.** History loads when it is opened (the first chunk every page loads goes
  from 474 KB to 256 KB); Now and the transport bar read nothing while their tab is hidden; owner
  jobs and decisions are read soon and then less often; a session wakes when its window's run ends;
  the Python tests run in parallel (`pytest -n auto`, about 50 seconds).
- **Measured ceilings for a listening's passes.** A listening that sets no bound sends 640 new
  tokens a pass, 512 for an informed return, and 768 with a 512-token reasoning budget for a
  Thinking model: of 873 retained MOSS-Audio passes, 99.6 % of those that ended by themselves fit,
  and the 173 that ran to 1,024 tokens took 9.1 hours. Speech keeps Oída's recipes; a bound asked
  for is sent as asked; `KHIPU_CALIBRATED_PASS_LIMITS=0` turns them off.
- **Audio decisions.** The launcher supervises an optional audio decision model
  (Qwen-Audio-3.1-Jev-Tiny, `jev_python`, `jev_checkpoint`, `[ports] jev`) and tells Oída where it
  answers; a listening may take Oída's routes `auto` or `auto-speech`, which choose the AKOÚŌ route
  from the audio. Opt-in; tried on retained audio only.

## 0.13.0, 1 December 2026: Khipu - Centaur Listening System, and Khipu Remote

The first public release. 0.12.0 was never released on its own; its work (Khipu Remote, arrivals
and the listening queue) is in this version. Orders in plain words need Oída 0.17.0 or later.

Not yet qualified on a phone or with a model: what is below is implemented and tested, and was
exercised against stub owners and a simulated microphone.

- **Arrivals** (`khipu/arrival/v1`, [contract](docs/contracts/arrivals/README.md)). Audio is
  delivered to `POST /api/owner/arrivals` as a raw body with one key, its digest and a declared
  sheet; it is accepted while a run is active or the transport is held, streamed to an
  operator-level store, measured, and kept 14 days after its last listening. Only plain audio
  containers are kept. A run names an arrival as `arrival:<id>` and hears a copy checked against
  its digest; a container Oída's reader does not open (MP4/M4A, WebM, raw AAC) is heard as the
  requested window decoded to WAV, and the run says so. A note sent with it becomes a human account linked once to the record of its first
  listening, never a heard claim; a place, attached to one recorded take on request, stays in
  Khipu. The note is the listener's own: it is written, corrected or withdrawn from a person's
  page until it is linked, and an agent's delivery carrying one is refused.
- **Khipu - Centaur Listening System: the interface** (DESIGN.md §13, built). The wordmark reads
  Khipu with its full name under it, and so do the title and About. listening.md's family as the
  look: lilac paper, plum titles, rose navigation and a violet action in light; black, white ink
  and a lilac accent in dark; two new text roles (`--title`, `--nav`); every gate measured again.
  Bricolage Grotesque and Geist Mono bundled with their licences, never fetched. The rail starts
  with **Listen**: Now (where Khipu opens), Sessions (saved, form, or in words; preview; "Put in
  line") and Line (Next, Remove). Signals becomes **Sources** with Radio, Pools and Inputs.
  **Connections** holds the phone, agents' switches, the relay and Station sharing; Settings keeps
  Appearance and About. Khipu Remote's tabs are Now · Send · Line · Session · Runs: the Session tab
  orders a session three ways, the Line holds the whole line, and Now shows what is heard with
  "Skip this audio". `/` opens Now; `/remote#queue` still opens the Line.
- **The relay** ([contract](docs/contracts/relay/README.md)): a closed session's editorial
  publication handed once to a receiver at a loopback address the owner sets, with a receipt,
  under its own decision receipt naming the relay settings and their revision. The settings
  (`khipu/relay-settings/v1`) only narrow the publication: chains, accounts, moves, reports, a
  person's notes, and audio by its source (a station's never; a pool's as its folder says; the
  phone's as released; an input's none yet). A session marked private is never handed. A missing
  receiver is tried again with growing pauses for a day, then the hand-off is failed and can be
  handed by hand. `GET /api/owner/relay`; settings and the hand are the owner's, from this
  computer. A stand-in receiver, `python -m khipu.relay_receiver`. The Station reads a listening
  session as `session:<id>` with its moves and final reports (content `session_report` under the
  new `reports` setting, `session_title` under program names). Parts of a long session and live
  hand-offs are not built.
- **Agents and sessions** ([agent access](docs/contracts/agent-access/README.md)). What an agent
  may reach is the owner's, per workspace (`khipu/agent-access/v2`): radio, pools and local
  deciders on; the computer's inputs, other deciders, generation, Discovery and a person's notes
  off; 3 hours of listening on the agent's own word; reports on. Every refusal names its switch,
  and the switches are read again when the line starts a session. A `v1` file reads as `v2`.
  `khipu-mcp` gains `pools`, `session`, `session_brief`, `report`, `prepare_session`,
  `start_session`, `stop_session` and `write_report`; an order for another workspace is refused
  naming both. Reports (`khipu/session-report/v1`): free Markdown on a session, by its authors,
  with the records it cites checked against the session, revisions, drafts and answers, and the
  session's own basis (sources, windows, preset, model, decider) kept beside the text. An agent's
  stop is recorded as the agent's. Settings → Agents shows every switch.
- **Orders in plain words** (`khipu/direction/v1`): `POST /api/owner/direction` sends a sentence,
  in Spanish or English, with this workspace's names and the order's shape to the local planner
  through Oída (which needs its new `POST /reasoning/workspace/direction`), and validates the
  order it returns without repairing it; nothing starts until the person confirms, and then the
  session is recorded as proposed by a model and admitted by its owner. Saved session orders
  (`khipu/session-preset/v1`). The examples of the owner's message are kept with what a person
  would write for each.
- **Recursive listening in sessions** ([contract](docs/contracts/decisions/README.md)): after a
  window that ends a sound unit, the session offers moves with fixed arguments (a new window of a
  station or another station; at a file's end the next file, a file not yet heard, a heard file
  near or contrasting, the same window through another mode; another input or kind of source) and
  a decider chooses one through Oída's decision routing: `akouo`, `rules`, the admitted local
  planner or another provider, falling back to `akouo` and then to the fixed rotation, each said.
  Context: this session, another session, or the workspace. Every decision is recorded
  (`khipu/decision-record/v1`), can be marked by a person (`khipu/decision-mark/v1`) and exported
  locally (`khipu/decision-export/v1`). Decision exercises (`khipu/decision-exercises/v1`): `akouo`
  passes 10 of 10, `rules` does not; the local planner is admitted only by naming a passing result.
- **The line** (`khipu/listening-line/v1`, [contract](docs/contracts/line/README.md)): the
  listening queue with sessions among its items. One thing is heard at a time; a running session
  gives way at its next boundary (never inside a window, nor inside a file heard whole) to the
  agenda, to an item marked "next", and, when it is the background, to anything that waits; it
  returns afterwards under the same id. "Next" and "skip" are the owner's. An order for a
  workspace that is not open waits in that workspace's own line. `GET`/`POST /api/owner/line`,
  `…/{id}/next`, `…/{id}/cancel`, `…/skip`.
- **Sessions** (`khipu/session-order/v1`, `khipu/session/v1`, `khipu/session-brief/v1`,
  [contract](docs/contracts/listening-sessions/README.md)): a long listening over stations, pools and
  the computer's inputs, in any mix, with a fixed rotation; open, bounded (hours or sounds) or
  pulsed; each window one run of Control that names its session; a preview with its expected
  listenings and disk, refused under the disk floor; ceilings the owner sets
  (`khipu/session-ceilings/v1`); an end always said; a stop at the next boundary; a restart leaves
  a session `interrupted` until its owner continues or closes it. Recursion, the line and the
  desk's pages for sessions come next.
- **Pools** (`khipu/pool/v1`, [contract](docs/contracts/pools/README.md)): named sets of folders
  inside the allowed roots, kept per workspace, each folder enabled or not and with its rule for
  the log; a folder read again on request with the folder index's limits; the files of a pool
  with when each was last heard in this workspace and how often. The pool `remote` lists the
  arrivals. Signals has a Pools panel. Arrivals are now **kept until removed** by default; the
  former 14 days after the last listening is a setting (`khipu/arrival-retention/v1`).
- **A person's notes, two switches.** Station sharing has "A person's notes", on by default: the
  Station shares the text of a person's account marked as theirs, or, off, only that the record
  exists. Settings → Agents has "A person's notes", off by default: on, `khipu-mcp` gives an agent
  the note and the account marked as a person's words (`khipu/agent-access/v1`,
  `/api/owner/agents/access`); only the owner sets it.
- **The listening queue** (`khipu/listening-queue/v1`, [contract](docs/contracts/listening-queue/README.md)).
  Orders wait until Khipu is free and are dispatched once at most from the transport's tick; a
  paused or stopped transport keeps them. A long sound can be heard whole as a chain of windows.
  Runs and programs record where their order entered (`request_origin`). An order's hold on an
  arrival names its workspace and ends with the order's own date, so no arrival stays queued
  beyond it.
- **`GET /api/owner/monitoring/brief`**: what runs, what waits and the last results, in a few
  kilobytes, with no listening text.
- **Khipu Remote** (`/remote`): a page of this Khipu for a phone, opened where the desk opens,
  with a Home Screen shortcut. Now, Send (a file or a recording: WAV or AAC, the microphone asked
  for without treatment and what it granted declared), Queue and arrivals, Runs with their
  account. It steers a live program's attention, reads the agenda and costs, plays an arrival
  under the playback session, and keeps takes on the phone until Khipu confirms them: a take is
  sent when the operator sends it, only a sent take whose answer was lost is sent again by
  itself, and a refused one never is. A take is kept in parts as it is recorded, at about the
  size of its file in memory, and recovered if the page is closed mid-take. An order hears the
  first seconds, a window from a chosen second, or the whole sound, with the preset's own seconds
  unless changed; Runs gathers a program's listenings under it.
- **`khipu-mcp`**: `now`, `arrivals`, `queue` and `send_arrival` (from the one folder the host
  names), `prepare_listening` with an arrival and `start_listening` with `enqueue`. An agent's
  deliveries and orders are attributed to it. Through this server an agent attaches no note,
  reads neither the listener's note nor the human account it becomes, and delivers files whose
  names keep their accents.
- **Corrections before release.** An agent's `report` tool reads as that agent: its own drafts
  and the final reports, never another author's draft. A stop wakes a session resting between
  pulses, with its reason said first, and a rest ends with the session's time. An agent that
  continues its interrupted session meets the switches as they are now. An order held in another
  workspace's line keeps the owner's approval and its class. The decisions contract and the
  switch for other deciders say that such a decider receives the names the moves carry.
- **The documents** describe what runs: plan and phase records left the tree, Eval is described
  by its views, the README is written for a new reader, and a test checks every local link.
- **Separating experiments from an operator's own Khipu**: the browser checks take their base
  from the checkout's configuration, `stack.py status` says which branch and commit each service
  runs, and the private-source guard refuses tailnet names.

## 0.11.0 — 2026-11-18: an MCP server for agents, and a default listening agent

- `khipu-mcp --profile read|listen --agent <label>` (also `python -m khipu.agent_mcp`) is an MCP
  server on stdio for any agent host or MCP client ([guide](docs/agent-mcp.md)). It speaks with
  the trusted local host's owner context over the same loopback transport as `eco_bridge` (numeric
  loopback origin, no redirects, no proxies) and reads `/runtime.json` on every call. `listen`
  acts only in its configured workspace and sends the generation it finds; `read` without a
  workspace follows the one Khipu runs. Khipu runs one workspace at a time, and `status` says when
  it runs another. The host decides which agent gets which profile; the label is attribution in
  request ids (`agent-<label>_…`), never authentication. `eco_bridge` stays as it was.
- **Two profiles, fixed tools.** `khipu-read` reads: status, sources and stations (the registry
  row, never a stream), presets, runs and programs, the retained account of a listening, retained
  executions, the Station's owner preview, inscriptions, the agenda, costs and the reasoning
  budget. `khipu-listen` adds preparing a listening from an existing preset (with minutes, a run
  preset becomes a loop of that listening bounded in time), preparing a relistening of the Library
  clip linked to a run's record, starting, stopping what the agent started and reconciling. Each
  tool is bound to existing routes (`ROUTES`), and a test checks them against the application.
  There is no generic call, and no tool for covenants, credentials and providers, model profiles
  or downloads, budget or configuration, presets, Station or log publication, receipt withdrawal,
  listening-profile authorities or transport resume.
- **An exact preparation.** A preparation executes nothing (it reads and calls the plan preview)
  and returns the payload, a SHA-256 over the payload, workspace, generation and agent, and
  whether it fits the envelope. A start sends exactly that payload, once: another digest, another
  payload or a new generation is refused. An uncertain start or stop returns `unknown` and is never
  repeated; reconciliation only reads.
- **The envelope.** Oída in an approved profile with a model (`--oida-profile`; `stub` never
  fits), local reasoning providers and contexts only (no web), no external or cloud audio, no
  generation, no decision routing, no Discovery, no microphone, and programs bounded in minutes
  (`--max-minutes`, default 60) with a real deadline (`deadline: cancel`). A listening outside it
  starts only with `envelope: approved_by_owner`, which the host sets after its owner approves. A
  station whose terms forbid analysis is refused; one whose terms are unread is admitted for local
  analysis and the preparation says that nothing heard from it may be published.
- What reaches the agent carries no local paths, loopback addresses or private network names. With
  `--hold-marker`, `status` says whether a file the operator uses as a hold marker exists, and
  reads nothing else.
- **A default listening agent** ([docs/listening-agent](docs/listening-agent/README.md)): Arpa, a
  model of an agent that listens with Khipu when its keeper asks and keeps the record. Its
  identity, its guide to listening through the MCP server, the listening record and its voice are
  a starting point for any host.

## 0.10.0 — 2026-11-14: sessions of circuits, held windows, one source registry

- A listening selection may bound its model passes: `max_new_tokens` (a ceiling under each of
  Oída's recipes) and `thinking_budget` (the reasoning a Thinking model gets before it must
  answer). Khipu sends them only to an Oída that lists `pass_limits` in its listening options
  (Oída 0.16.0) and refuses the listening otherwise, since an older Oída would ignore the fields.
  A selection without bounds is sent, and identified, exactly as before.
- One source registry (`khipu/sources/v3`, `src/khipu/sources.json`), read by Khipu and by its
  radio supervisor, replaces the packaged radio catalogue. Each source carries the reading of its
  terms (when, which pages, what they allow), its state (admitted, candidate, excluded, or
  unchecked when its terms have not been read) and, once surveyed, a measured profile. Five uses
  are kept apart: analysis, text publication, temporary recording, live listening and window
  replay. Khipu's station list is projected from it: its 54 stations, unchecked unless their
  terms were read, and the five admitted Locus Sonus microphones. Each station says what its terms
  allow (`terms`, `analysis`).
- A station whose terms were read and do not allow analysis is refused for a listening, a circuit
  or a modulation route, and is left out of Oída's generated capture manifest: SomaFM's eight
  channels (its terms forbid capturing the streams for any purpose without written permission)
  and the broadcasters whose terms ask for permission (KEXP, RNZ, Monte Carlo Doualiya, RTS,
  Triple R, Fine Music Radio, Resonance FM, Radio Rivadavia, Shonan Beach FM). A station whose
  terms have not been read stays available for local analysis, as before; nothing heard from it
  may be published or kept. `scripts/check_radios.py` reports on the streams and no longer
  writes the catalogue.
- The situated loop is divided along its seams (`SituatedLoop`: candidates, decision, admission
  of the decision, execution, and the listening that records), with no change of behaviour.
- A circuit can hear the same live window again. Where the registry's terms allow temporary
  recording and Oída's capture source declares a lease
  (`scripts/generate_capture_manifest.py --leases`, on an Oída that holds window leases), the
  circuit asks Oída to hold each window it hears, is offered its re-listenings while it is
  held, and names the lease and its digest for each. The lease ends at the circuit's next
  window, at its end or stop, and at most thirty minutes after the capture; the chain keeps the
  deletion receipt ([listening circuits](docs/listening-circuit.md)). The frozen Selection
  contract is unchanged. The manifest generator also removes a radio whose terms, since read,
  refuse capture.
- A loop can be a session. A loop runs its policy's own steps (it never ran more than twelve
  before). A circuit that names `session_windows` chains loops under one run memory until its
  windows are heard or `session_hours` have passed, each loop its own chain, so a session of
  hundreds of windows costs the same time and room per window (`SituatedRunner.follow_session`).
  A live station whose capture fails is cooled and the circuit moves on; `max_failures` in a row
  end the loop. The run memory reads the stored revision back after a refused write, so a write
  whose answer was lost no longer leaves the memory unsynced for the rest of the run.
- Choosing. Two station patterns: `novelty` now prefers the station that may still say
  something new (never heard, then the fewest repeated or declined accounts, then the router's
  least sure reading), and `daylight` prefers stations where it is day, by the registry's time
  zones. After each listening the circuit notes whether the account was declined or repeats the
  station's last one, counts both in the run memory and tells the next decision. The decider is
  told how often the run made each offered move, where Oída reads the counts.
- A score for circuits (`khipu/circuit-score/v1`): a LISTENING.md whose policy block names the
  stations, the rules and the bounds. `scripts/circuit_score.py` prints its digests and the run
  it sets; the circuit's rules carry them, so a chain says which score set it. A score for
  publication takes only admitted sources. `scores/proposed/open-microphones-circuit` is
  proposed, not adopted. A score may name a memory rest (`memory_rest`), for a session driven
  from outside Khipu; a score that names none keeps its digest.
- Circuits in Khipu's own pages. Routing has a Circuit group (the stations with each one's
  state in the registry, whether Oída can capture it and whether a window of it may be held;
  pattern, dwell, cooldown, depth, failures, a session's windows and hours, soundings) and
  loads a circuit score, which sets the run and starts nothing. The plan preview says whether
  the circuit can run, and why not. History shows a circuit's moves and its run memory, with a
  link to Akousmata's Runs; the Observatory marks the stations heard and the soundings.
- The Station projection adds three event kinds, `listening.circuit_move`,
  `signal.station_cooled` and `listening.window_released`, with typed facts only. A move says
  what was offered and chosen; a run's admission names the digest of its options and of the
  score that set it; a listening event carries the time it took (`latency_ms`, `listen_ms`,
  `generate_ms`). A session's records are checked by digest on every reading and read whole
  once, and Oída is asked about its decisions twenty-five at a time, so a long session is read
  within the time a request allows.
- A session's later loops first hear a new window as the session began (they took the preset of
  the last re-listening), and the session's next loop keeps the window the last one ended on:
  a loop released it as it ended, and a third of a session's windows were heard once.
- A run stopped between a circuit's moves is stopped, not failed. A listening its owner says
  failed, with a finished receipt that names nothing published, ends the run failed; it was
  left for review, which holds admission. Each sounding of a loop is heard under its own
  operation, and a circuit is not offered a re-listening its run cannot make.
- Ten more Locus Sonus microphones are admitted (fifteen in all), chosen from a day's survey to
  differ in how they sound, each qualified by one bounded capture heard with DSP alone. The
  capture manifest leaves out a catalogue station whose terms refuse capture.
- akouo-contract 0.13.1, the bytes Oída vendors.

## 0.9.0 — 2026-11-04: listening circuits

- A routed situated loop may run a `circuit` ([listening circuits](docs/listening-circuit.md)):
  station rules (dwell, cooldown, pattern, recursion depth, frame, speech permission), radio
  moves (a new window of the current station, or another listed station), soundings by purpose
  from GERM's catalogue (Small Music, Small SFX), and Oída's `akouo` decider by default. The
  decision request carries the circuit's context; every executed move is declared with the
  listening it produces (`earworm/listening-circuit/v1`, written by Oída on the record); the
  run's memory (`earworm/run-memory/v1`) is folded after each listening and kept in Akousmata
  compare-and-set. A live station heard again is new audio and no longer ends the loop as a
  repeat. The decider cannot change a candidate's generator, purpose, duration or source kind.
  Loops without a circuit, and the frozen Selection contract, are unchanged.
- Vendor akousma 0.11.0, akouo-contract 0.13.0 and akousmata 0.10.0.

## 0.8.1 — not released on its own; its repairs are in 0.9.0

- Bind Train L3 to the active owner workspace, reserve terminal ledger capacity,
  and retain bounded recovery after source withdrawal or full legacy stores.
- Enforce cancellation, total request deadlines and output budgets; retain unknown
  dispatch outcomes without automatic replay. Offload blocking API work.
- Issue research review packet v2 from exact prepared evidence, share strict run
  validation and resolve admitted re-listen citations.
- Recover uncertain research submissions through owner-side abandonment; expose
  withheld Train recovery without content, and label attributed source reports.
- Index lineage reads per request and verify both frontend seals after builds.

## 0.8.0 — 2026-10-21

- Show research-informed returns in the existing views: the initial and returned
  account side by side, every consulted Sonic Field or local source with its
  locator and exposure, what changed, and the provider's fallback when one was
  used. Bounded research recipes are previewed and started from the reasoning
  workspace; selected local passages stay local (Oída 0.14.0).
- Add Eval's `khipu/research-study-*/v1` contracts and
  `scripts/check_research_study.py`: structural scores, blind review packets
  that show any re-listen a reasoner received, and exact reviewer agreement. No
  ranking or quality claim.
- Train custody works on a real encrypted volume: the volume check reads
  encryption and the image/mount/device binding from `hdiutil info` (attached
  bundles cannot be opened by `hdiutil isencrypted`, and `diskutil` reports no
  `Mounted` key), refuses a mount whose parent Khipu can write, and turns a write
  to a vanished volume into 503. `docs/train/CUSTODY.md` and
  `scripts/train_volume.py` give the operator's provisioning steps.
- Intake refuses duplicate bytes across actions and paths that leave their
  collection.
- L1 cycles are attempts: they return at once, render in a child process, can be
  cancelled in flight, stop at their time allowance or a transport stop, and are
  reconciled after a crash or volume removal, never replayed.
- L3 relistening is the first neural child route: one MOSS-Audio 4B Instruct pass
  through Oída (`incognito`, not stored), with a dispatch record before the call
  and the account kept on the encrypted volume.
- `khipu/train-research-exposure/v1` records consulted research; previews exclude
  such items, since consultation grants no training use.
- One store and corpus read per request and one volume identity check per
  operation (a record list took 4.3 s for 22 records, now about 0.3 s).
- Patched Node dependencies; certifi 2026.10.19.

## 0.7.1 — 2026-10-14

- Bring the LISTENING.md work onto the 0.6.1 line: the opt-in Inscriptions view and owner routes, full-file LISTENING.md profiles with scoped adoption and revocation, material terms, inscription history and the opt-in `khipu/station-inscriptions/v2` Station projection, and the bounded Eco client (`khipu.eco_bridge`). Train, owner event monitoring, remote transfer, the package reader and producer provenance from 0.6.1 are unchanged. New routes are classified in the operation policy.
- Select the reconciled owner cohort: akousma 0.10.1, akousmata 0.9.1 and akouo-contract 0.12.1, each built from its committed source and verified by bytes.
- Source verification receipts keep the 0.6.1 model (written outside the checkout); the writer now refuses an existing receipt, and its source identity also covers the web reader sources and their build configuration.
- 0.7.0 named an earlier local line that was never published; that label is not reused.

## 0.6.1 — 2026-10-08

- Remove four historical development documents rejected by the release source check and direct current navigation to maintained operational guides. Original evidence remains in the sealed private audit packet.
- Synchronize source, frontend and installed package versions; preserve the immutable 0.6.0 tag.

## 0.6.0 — 2026-10-08

- Integrate the completed local audit repairs, bounded response disclosure, owner recovery, package provenance, workspace maintenance, and local expansion controls. Train V1 remains a preparation foundation; the real-corpus study and external qualification remain deferred.
- Source release only; no package registry publication or service activation.

