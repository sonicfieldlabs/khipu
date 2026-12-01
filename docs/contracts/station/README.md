# Listening Station contracts

Phases T1 and T2, 23 September 2026. `src/khipu/station_projection.py` (T1) turns
receipts into events; `station_feed.py`, `station_api.py` and `station_settings.py`
(T2) journal them and serve them to the Station. `tests/test_station_projection.py`
and `tests/test_station_feed.py` cover them against constructed receipts and fake
owners. They were implemented and unit-tested on 23 September 2026; later that day the Station
section, its journal and its read-only loopback routes were runtime-qualified for one configuration
(a Library source, MOSS-Audio-4B-Instruct, the rules router and Stable Audio MLX), as the README's
"What does not exist yet" says. Nothing else here is runtime-qualified.

The Listening Station is Khipu's Station page (`/station`, since 25 September 2026), whose
portable core is `web/src/station/` (MIT); a reader kept apart replays exported sessions with a copy of
that core. It reads only what Khipu shares, and these contracts are what Khipu shares. From 23 to
25 September it was a separate player, `SFL/station`, now frozen; its records are in
`docs/station-page/records/`.

## `telar/station-event/v1`

One event, derived from one retained receipt.

| Field | Meaning |
|---|---|
| `id` | `ev_` + 24 hex: a hash of family, kind, subject, native clock and a discriminator. Never of when it was read. |
| `family` | `signal`, `listening`, `processing`, `reasoning`, `routing`, `memory`, `graph`, `sounding`, `program`, `swarm`, `modulation`, `transport` |
| `kind` | e.g. `run.admitted`, `run.stage_completed`, `run.stage_started`, `listening.account_retained`, `listening.analysis_reused`, `listening.relisten`, `listening.generated_review`, `reasoning.decision_requested`, `reasoning.decision_completed`, `routing.admitted`, `routing.refused`, `memory.record_retained`, `memory.landmark`, `memory.acoustic_hypothesis`, `sounding.job_submitted`, `sounding.rendered`, `sounding.available`, `program.started`, `program.step`, `program.ended`, `modulation.applied`, `swarm.started`, `swarm.agent_joined`, `path.started`, `path.ended`, `discovery.started`, `signal.candidate_found`, `signal.candidate_listened`, `signal.candidate_failed`, `discovery.ended`, `operation.started`, `operation.completed`, `operation.failed`, `run.<terminal status>`, `graph.node_added`, `graph.edge_added`, and for a circuit (13 November 2026, additive) `listening.circuit_move`, `signal.station_cooled`, `listening.window_released` |
| `actor` | `role` (listener, route, reasoner, router, memory, generator, coordinator, owner), `lane` (`listener-N`), `deployment` (provider and model, reduced to their leaf) |
| `subject` | the owner, kind and native id the event is about |
| `refs` | the run, program, Swarm, chain, discovery, record(s), sound, operation, decision and routing-decision ids it names |
| `clock` | the native clock the receipt recorded (`execution`, `ingestion`, …); absent when the receipt records none |
| `order_at`, `order_basis` | what places the event: `native_clock`, `parent_clock` (the receipt's parent clock, because it recorded none) or `derived_from_related_receipt` (graph events) |
| `observed_at` | the projector's own clock, present only for `observed_live` events |
| `basis` | `observed_live`, `reconstructed_from_receipt`, `deterministic_derived` |
| `status` | the native status. Start events carry `admitted`/`started`/`found`, never the final outcome |
| `facts` | typed values only: stages, latencies, counts, modes, route presets, cycle and step (raw, with `index_convention: unknown`) |
| `content_ref` | what text belongs to this event (`record_summary`, `run_source`, `decision_reason`, `sound_title`, …), resolved at read time under current visibility |
| `evidence` | the store and the locator inside it |

**No content.** Summaries, tags, labels, reasons, claim text, errors and prompts never
enter an event. The tests plant `CANARY` strings in every such field and require
their absence.

**A run names what set it, by digest.** `run.admitted` carries `options_sha256` (the run's
options, canonical JSON) and, when a circuit score set the run, `score_sha256`,
`score_orientation_sha256` and `score_policy_sha256`. The options and the score's text never enter
an event.

**A circuit's events carry its vocabulary, not its words.** `listening.circuit_move` gives the
move (`relisten_same`, `switch_source`, `new_fragment`, `sound`, …), the layer, the depth, the ear
(an AKOÚŌ mode id), the router's confidence, the station id, whether the move heard a window anew
and whether that window was held, the chosen candidate's id, how many were offered, the decider it
fell back from and the families the router heard; for a sounding, the generator. The decider is
its actor. The router's alternative reading is content (`circuit_reading`), resolved at read time
under the decision-reasons setting, like a decision's reason. `signal.station_cooled` names the
station, the window it is cooled until and the failures in a row; `listening.window_released`
counts the listenings of a held window and says whether its audio was deleted. The router's
reasoning, its alternative reading, a failure's message and a lease's id never enter an event;
History reads them from the chain. A graph node of a circuit carries `circuit_station`,
`circuit_sounding`, `circuit_move`, `layer`, `ear`, `confidence`, `decider` and `held`. A Station
core that does not know these kinds or facts skips them.

**A listening says what it took, in milliseconds.** `listening.move` and `listening.relisten`
carry `latency_ms` (the whole call as Khipu waited for it, the acquisition of a new window
included) and, where Oída's receipt names them, `listen_ms` (its own total) and `generate_ms`
(13 November 2026, additive; a chain written before then carries none). A run's own listening
stage carries `listen_ms` and `generate_ms` beside its `latency_ms`.

**A listening session is a coordinator of runs.** `session.started` (timing, how many stations,
pools and inputs, recursion and its decider, whether a person or an agent ordered it),
`session.move` for each window heard (the move's number, its run and record, the kind of its
source: `radio`, `file`, `remote` or `input`, and for a station its registry id), `session.reported`
for each final report (how many agent and person authors, its revision, how many records it cites)
and `session.ended` (the end, windows, sounds, failures, seconds listened), all in the `program`
family. A file's name or path, a move's label and the session's title never enter an event: the
title is content (`session_title`, under the program-names setting), and so is a report
(`session_report`, under `reports`; a report a person wrote also needs `persons_notes`). The runs
that heard its windows follow as a program's do.

**Sound ids are aliased.** GERM's native sound ids can embed a slug of the generation
prompt, so events name a sound as `snd_` + 20 hex of its native id, including inside
graph node ids (`sound:snd_…`). The read path maps the alias back.

**Routing decisions are named, not copied.** `refs.routing_decisions` lists every
`oida/routing-decision/v1` id a decision carries, so the read path can apply
`ensure_routing_disclosure` before serving the event.

## `telar/station-timeline/v1`

One execution's complete reconstructed timeline: `session` (key, kind, id, status,
span), `basis`, `lanes`, `counts` (per family and per member kind; `failures` counts
terminal failures once), `events` in order with a `position`, `boundaries` (a reference
the stores could not resolve, with its reason), `problems` (a malformed receipt, stated
rather than crashing), `limits` (the Observatory projection windows the graph reuses)
and `cannot_establish`.

Session keys: `run:<id>`, `loop:<id>`, `chain:<id>`, `swarm:<id>`, `attention:<id>`,
`discovery:<id>`, and `session:<id>` for a listening session (`ses_…`, read from
`station/control/sessions.sqlite3` with its reports). A Swarm's agents get lanes `listener-1…N` in `agent_ids` order, and
their runs, attention paths and operations inherit the lane.

## `telar/station-sessions/v1`

The historical index: one row per replayable execution with its kind, status, span and
member counts.

## Fixtures

`fixtures/receipts.synthetic.json` holds constructed receipts, not executed ones.
`scripts/refresh_station_fixtures.py` regenerates `sessions.synthetic.json`,
`timeline.swarm.synthetic.json` and `timeline.run.synthetic.json`, and `--check` fails
when they are stale. The Listening Station copies them as its parity fixtures.

## Reading a workspace

`scripts/station_timeline.py --workspace <dir>` freezes each store with
`store_snapshot`, builds every timeline and prints counts; `--session KEY --out FILE`
writes one timeline to a new file outside the checkout. It applies no record
visibility and serves nothing.

## Serving (Phase T2)

**The journal.** `station/feed/feed.sqlite3` holds the events with a monotonic
`offset` under an `epoch`, like the public journal. Inserts are idempotent by event id.
A record gets the next workspace ordinal the first time it is journaled (`facts.ordinal`
on `memory.record_retained`), and an ordinal is never reused, even across a reset.

**The projector** runs in Khipu only while sharing is on, every 2 s while work is active and
every 5 s otherwise by default (set in the Station section). It reads Khipu's own stores
with plain read-only connections, incrementally by each store's `updated` column. Every
10 s (every 4 s while work is active) it reads records under Oída's archive visibility, and
at most every 30 s GERM's library (a slow read: GERM scans its whole library), and every
30 s it re-checks the visibility of every numbered record. A record that stops being
readable gains `memory.record_withheld`, and one readable again gains
`memory.record_available`. A transport mode change is one `transport.mode` event.

The first pass of each process reads the backlog and writes
`reconstructed_from_receipt` events; later ticks write `observed_live` events with the
projector's `observed_at`. Graph events are `deterministic_derived`, and are skipped
while the owner reads fail, so memories are never journaled as stubs. An owner outage
never stops the Khipu-owned feed, and the projector never raises into Khipu's work.

**Station routes, `/api/station/v1`.** All are GET only, refuse unless sharing is on, and
filter every response to the enabled streams. They follow Khipu's own peer rule,
as its pages do: a
loopback peer, or a trusted Tailscale Serve peer the ingress middleware has admitted for
Khipu's exact origin. A browser request made by another site or another origin
(`Sec-Fetch-Site: cross-site` or `same-site`, or a foreign `Origin`) is refused with 403,
as it is on every owner GET. Pairing is retired: no token is issued, and an old one is
neither needed nor checked. Until then these routes answered loopback peers only, refused
Tailnet ingress, and required a paired bearer token.

| Route | Returns |
|---|---|
| `hello` | `telar/station-hello/v1`: workspace, epoch, high-water offset, what is shared, projector health, producer, limits |
| `snapshot?tail=` | `telar/station-snapshot/v1`: hello plus the last events |
| `feed?epoch=&after=&limit=` | `telar/station-feed/v1`; a reset epoch or a cursor ahead of the journal is 409 |
| `content?ref=` | `telar/station-content/v1`: up to 50 `content_ref`s, each `shared`, `withheld`, `not_shared`, `missing` or `unavailable` |
| `sessions`, `sessions/{kind}/{id}/timeline` | the T1 index and timelines, from Khipu's stores and currently visible record cards |
| `audio/{alias}`, `peaks/{alias}` | a sound by its alias, and `telar/station-peaks/v1` (160 min/max bins from integer or float WAV, `deterministic_derived`) |

A sound's bytes play only under Khipu's playback session, as every other sound does. The
route was exempt while a paired token gated it.

**What may leave** is decided in the Station section (`telar/station-settings/v1`).

- **Content kinds**, each on or off: record summaries, tags, source labels, decision
  reasons, program names (off by default), sound titles, and a person's notes
  (`persons_notes`, on by default since 30 November 2026), and the final reports on a listening
  session (`reports`, on by default; a person's report also needs `persons_notes`). A record whose listenings are all a
  person's is shared only while both record summaries (or tags) and `persons_notes` are on, and
  its answer says `account: "person"`; otherwise it is `not_shared`.
- **Record text** is read through Oída's current-policy archive view, and a withheld
  record returns `withheld`.
- **A decision reason** is withheld when a routing decision it depends on is not
  currently disclosed, or when the record it reasons about is not readable.
- **Scrubbing.** Shared text has paths reduced to their leaf and has Tailnet hosts,
  private addresses and secrets removed.
- **Routing disclosure.** An event naming a routing decision that is not disclosed is
  withheld whole: only its identity and clocks remain.
- **Audio.** Generated sounds, input excerpts and research samples are separate
  switches, all off by default. Sound events carry `facts.sound_role` from GERM's own kind: `output`
  (`generated`, `output`), `input` (`recording`, `upload`, `import`, `discovery`) or
  `other`, which is never served. An input excerpt also requires every record it belongs to to be readable.
  Radio audio is temporary, except research samples: for a station opted in
  through the capture manifest, Oída keeps the exact input a preserving listening heard,
  and lists it at `/sources/research-samples`. Khipu projects each as a
  `sounding.available` with `sound_kind: research_sample`, `sound_role: input`,
  `audience: local` and `expires_at`, aliased `snd_…` from its Oída id. It serves one only
  when `research_samples` is on and the record is readable, from Oída's folder after
  checking its bytes against Oída's digest (409 otherwise, 404 once expired). A package
  never holds one: `audio.json` lists it as `not_included`, "research sample: local only,
  never exported". Oída's list is re-read at most every 30 s, so a new sample reaches
  History and packages up to 30 s after its listening.
- **Inputs in History.** A session timeline carries, for each of its records, the input
  sounds their owners list now (GERM library copies and Oída research samples), placed at
  the record's time with `order_basis: derived_from_related_receipt`.

**Owner routes, `/api/owner/station`**: `settings` (GET, PUT with `expected_revision`),
`status`, `preview` (exactly what the Station would read now), the packages below and
`journal/reset` (with `expected_epoch`). The settings contract keeps its `clients`
field, which is read, ignored and written empty, so an older file still loads and its
token hash goes at the next save. The `pairing` routes were removed on 25 September 2026
and answer 404.

## Packages (Phase T3)

`telar/station-package/v1` (`station_package.py`) freezes one execution for offline replay. It
is written by the Station section, or by `POST /api/owner/station/packages` with a session key,
to a new directory in the workspace's Khipu state (`station/feed/packages/<session>-<UTC time>`).

- `timeline.json`: the session exactly as the Station route serves it, with the enabled streams,
  workspace record numbers, and routing-dependent events withheld when undisclosed.
- `content.json`: every content reference in it, resolved at export time under the sharing
  settings and current visibility, each item in its state. Withheld text is never resolved into
  a package.
- `audio.json` and `audio/<sha256>.<ext>`: only when audio is requested, and only sounds the audio
  switches admit (an input excerpt also needs its records readable). Files are named by the
  digest of their bytes, copied and re-digested, with their peaks. Each file is at most 64 MiB,
  and 512 MiB in total.
- `manifest.json`: producer, workspace, session, audience `local`, the sharing settings in force,
  counts, and the SHA-256 and size of every other file.

Staging is private and promotion is an atomic no-replace rename. Every JSON file is scanned for
home paths, Tailnet hosts, private addresses and credentials before promotion. An existing
directory is never replaced. `GET /api/owner/station/packages` lists packages with their
verification, and `GET /api/owner/station/sessions` the sessions.

`GET /api/owner/station/packages/{name}/{file}` (and `HEAD`, without a body) serves a
package's `manifest.json` or a file its manifest lists, and nothing else. The Station page's
Packages mode reads it and checks every file's size and SHA-256 against the manifest before
using it; the route makes no integrity claim of its own. It keeps the rules of the Station's
former package server:
- a name matches `^(?!\.{1,2}$)[A-Za-z0-9._-]{1,160}$` and a file
  `^(?:[a-z_]+\.json|audio/[0-9a-f]{64}\.[a-z0-9]{2,5})$`;
- no component, the packages directory included, may be a symlink;
- the file is read through a no-follow descriptor, checked against its path by device, inode
  and real path;
- a manifest is at most 1 MiB, another JSON file 32 MiB, and an audio file 128 MiB;
- responses are `no-store` and `nosniff`, and package audio needs the playback session. `scripts/export_station_package.py`
verifies a package and copies it byte for byte to a new directory, checking the copy. A
package is private and local, not publication, and a later withholding does not recall a copy.

### Replay reconciliation and paging (Phase C, 24 September 2026)

The journal remains immutable. Its cursor advances over disabled families as well as
visible events. A consumer must therefore replace its disclosed projection on a sharing
revision change and periodically replay from offset zero to notice owner permission
changes that do not append events. Station does this on the first poll after five seconds
since its last successful replacement, and immediately for a changed hello sharing
revision. Replacement is atomic after all pages arrive. A page includes
`settings_revision`; mixed revisions or epochs cause a fresh read. Station refuses a
replay exceeding 200 pages of 500 journal entries instead of declaring it complete.
This bounded full replay prioritizes correctness; incremental owner revision receipts
and large-journal performance remain Phase E work.

History enriches the selected session through exact owner record lookup, then filters
and finalizes its events. `position` is contiguous in the returned view, with the order
`(order_at, evidence.store, evidence.locator, id)`. `counts_scope: returned_view`
qualifies `counts`; `session_totals` retains pre-filter receipt totals separately.
`sounds` continues to count rendered outputs; the `sounding` family count also includes
available inputs. A missing record boundary distinguishes owner denial from a failed
lookup. Packages use this same finalized History projection at export time.

`GET /api/station/v1/sessions` accepts `limit` (1–1000; default 200) and an opaque
`cursor` returned as `next_cursor`. Pages use descending `(started_at, kind, id)`
keys rather than offsets. `has_more` states whether another page exists. Refresh from
the beginning to discover new sessions. `counts` describes the whole loaded index;
`problems` reports receipt-store failures or the 100000-row history read ceiling.
The ceiling is explicit, not a claim of an unbounded archive. Operations use the same
100000-row ceiling. Indexed historical queries and throughput tuning remain Phase E.

Projector receipt marks are `[updated, id]`, with lexicographic continuation and
`has_more` per store. Legacy timestamp-only marks replay that timestamp once during
upgrade. Receipt writers must advance `updated` when changing a row; a mutation with
an unchanged clock behind the cursor cannot be inferred by the reader.

Hello supplies `freshness_budget_seconds` (at least 30 seconds, otherwise three idle
projection intervals). Station distinguishes STALE, DEGRADED and PAUSED from LIVE.
A recent HTTP check alone is insufficient: the projector must be running, its last tick
must be recent, and owner reads must be healthy.

### Transactional offline export (Phase D, 24 September 2026)

Package creation stages privately, verifies the entire staged artifact, then re-reads
its dependencies before atomic no-replace promotion. The final pass clears owner
metadata caches, reconstructs the disclosed timeline, re-resolves content answers,
re-authorizes included audio and hashes its current bytes. Any changed timeline,
content, resource permission, bytes or settings aborts the build and removes staging.
The settings revision is checked under its lock immediately around promotion; owner
network reads and audio hashing do not hold that lock. Completed package directories
are mode 0700.

The manifest records an `authorization` dependency receipt: revalidation protocol,
settings revision, timeline/content digests and included audio aliases/digests. This
is producer metadata, not a signature or an independent proof of authorization.
Owners are separate services: final validation is a sequence of fresh checks, not a
distributed transaction or permission lease. A change after a resource's last check
cannot be atomically excluded without an owner-side commit/lease protocol. A later
revocation cannot recall an already completed offline copy.

The Python verifier and Station readers reject malformed manifest fields, duplicate
paths, unsupported files, missing timeline/content/audio indexes, invalid digests,
excessive sizes, mismatched session identity, duplicate content/audio identities and
index relationships that contradict the manifest. Python verifies every listed byte;
Station verifies timeline/content/audio indexes before replay and audio bytes on demand
before playback. The local package listing validates the manifest envelope only and
reports `awaiting_verification`; opening a package reports indexes verified. Neither
status authenticates the producer. Existing valid v1 packages remain readable; the
new authorization receipt is optional for older packages.

### Bounded work and diagnostics (Phase E, 24 September 2026)

The runtime projector has separate native-receipt and owner-refresh threads. Slow owner
reads no longer hold the next native tick. Each owner refresh gets a 35-second network
budget; stale-epoch results are discarded. Receipt watermarks, transport marks and
visibility marks commit with the events they describe. Reset compares/rotates the epoch
under the projection lock. Synchronous `tick()` remains available for isolated fixtures.

Metadata reads use per-key single-flight and a process-wide maximum of four in-flight
metadata jobs, with no pending queue. A content caller can stop waiting while the shared
metadata load finishes for another reader. Metadata jobs have their own 35-second network
budget. Record visibility and audio/routing authorization are freshly checked; permission
results are not shared through this cache.

Content responses have a four-second response budget and at most eight in-flight content
jobs process-wide. Budget exhaustion yields explicit unavailable items and `partial: true`;
unstarted work is not queued. Owner timeouts use the remaining budget. An already-running
network call can finish after browser cancellation; these worker limits still apply.
Feed/snapshot disclosure reads have a four-second owner budget and History has a twenty-
second owner budget. These bound owner waits, not arbitrary filesystem/CPU stalls. Station
also gives a whole Live poll a thirty-second deadline, preserving the existing event cap.

Hello/status read epoch, high-water and count in one SQLite read transaction. Feed cursor
reads also use a single read transaction. SQLite failures record operation, extended
code/name, duration, WAL byte size, disk free bytes and process maximum RSS. They log no SQL,
receipt content or paths. The last twenty failures are available in owner status; failures
also reach the process logger, including constructor failures. Checkpoint and memory-pressure
states explicitly say when they were not sampled. No blanket I/O retry or live pragma change
is introduced. The historical SQLITE_IOERR remains unresolved pending runtime evidence.

`GET /api/owner/station/packages` now reads only bounded manifest envelopes and returns
`awaiting_verification`. An explicit `?verify_files=true` performs full integrity checks.
StationPanel uses that explicit path for **Verify package files**, not its idle poll. Its
refreshes are single-flight, obsolete reads are aborted, hidden-page polls pause, and the
session selector refreshes periodically or after actions. Session index reads skip operation
payloads they do not use. Historical read ceilings remain explicit as documented above.

### Phase F media and reader maintenance (24 September 2026)

Capture manifest regeneration merges by source ID. Existing operator consent,
retention, research attestation/TTL and apparatus metadata survive an unchanged
run. `--research-sample ID` with the operator's attestation explicitly opts in or
updates that source; `--remove-research-sample ID` explicitly removes its opt-in.
`--probe` updates observed format provenance without granting consent or changing
policy. `--dry-run` prints the proposed manifest and a semantic diff without
writing. No historical capture receipts are rewritten.

Derived WAV peaks now include `analyzed_start_seconds`, `analyzed_end_seconds`
and `partial`, alongside full `duration_seconds`. Reading is capped at 900 seconds
and 32 MiB of sample bytes; partial bins describe only the stated prefix. Bins
retain min/max across all channels and silence remains zero. PCM 8/16/24/32,
IEEE float 32/64 and valid extensible headers are supported; invalid format sizes,
encoding, alignment and truncated data yield an unavailable response.

Station validates hello/feed cursors, nested timeline/session records and peak
bins before use. Live and offline package readers preserve partial peak extent.
Research card/player policy uses its own sharing switch and known expiry;
research samples remain local and excluded from packages. Server authorization
continues to decide whether bytes may be disclosed.

## Editorial publications

A publication may also be narrowed by [the relay's settings](../relay/README.md), which only
take away (content, events, audio by its source); the grants, releases and decision below still
govern what remains.

`telar/station-publication/v1` (`station_publication.py`) is a package written for a named
**editorial** audience. The Station section's sharing settings govern the local Station and do not
decide a publication. It carries the authority the publication-case exporter already requires,
applied to a session.

- **Projection.** Every stream; record summaries, tags, source labels, decision reasons, sound
  titles and final reports; never program names nor session titles; generated sounds and input excerpts; never research samples. The
  finalized History timeline, with routing-dependent events withheld as always.
- **Records.** A record's summary and tags travel only while Akousmata holds a current grant for it:
  an editorial grant for the named reviewer group, or its publication grant when no group is named.
  Otherwise the answer is `not_shared` with Akousmata's state as the reason. Being unable to ask is
  reported as `unavailable`, never as a refusal.
- **Audio.** A sound's bytes travel only under an exact audio release for the `editorial` audience
  (`audio_release.py`) naming these bytes. The release binds to the record whose audio they are,
  found by content hash, and that record also needs its grant. A render that no record carries binds
  to GERM's own identity for it: asset `germ:<library key>`, with the digest of its sound id, key,
  kind and memory links as the record digest. GERM's sound ids can embed a prompt slug, so only the
  opaque key is written out. A sound that is neither is described, not published.
- **Decision.** The editorial disclosure decision that publication cases use, approved over this
  exact projection: the session, the reviewer group, every record's digest, every included sound's
  digest, and the digest of the timeline, content, audio index, authority and projection together.
  `POST /api/owner/station/publications/prepare` returns the unapproved decision with a `review`
  block that lists records without a grant and sounds needing a release, with the exact values
  `scripts/record_audio_release.py` takes. The review block is not part of the approved scope.
- **Producer.** A committed, clean Khipu: the producer names its commit and `tree_dirty: false`, and
  a dirty checkout is refused.
- **Build.** `POST /api/owner/station/publications` (session, optional `reviewer_group`,
  `include_audio`, and the approved `decision`) stages privately, verifies what it staged, reads
  everything again from the owners and Akousmata, fresh, and promotes to
  `station/feed/publications/<session>-<UTC time>` only if the scope, the decision and every byte
  are unchanged. `GET /api/owner/station/publications` lists them, fully verified.
  `scripts/export_station_publication.py` drives prepare and publish over loopback and copies a
  verified publication out.
- **Verification.** Every package check under this contract and audience, plus the producer, the
  decision receipt, a grant for every shared record text, a release for every included sound, and
  included sounds equal to the approved ones.

A completed publication cannot be recalled by a later revocation; its manifest says so. It is
editorial, not public: no public audience exists for sessions.

`scripts/export_history.py --audience editorial --decision FILE` writes an editorial history under
the same kind of decision, over the history's substance (producer, workspace, dictionary, counts,
sections). `--prepare-editorial-decision FILE` writes the unapproved one. An editorial history also
names a committed, clean Khipu.
