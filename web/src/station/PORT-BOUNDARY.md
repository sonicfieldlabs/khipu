# Port boundary: what an embedding takes from the Station core

The Station's player lives in this directory (MIT, see `ORIGIN.md`), and Khipu's Station page is
its host. A reader kept apart from Khipu replays exported Khipu sessions with the same reduction
and panels. Its copy comes from this directory and names the Khipu commit it came from (Khipu
`0156bba`; first `b6909e1`), refreshed by a vendoring script of its own.
This note says what such a copy takes, what it leaves, and which interfaces stay stable so the copy
can be refreshed and checked against the parity fixtures.

## Taken: a frozen timeline, reduced and shown

| Module                                                                  | Why it travels                                                                        |
| ----------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `contracts/types.ts`, `validate.ts`, `packageManifest.ts`, `content.ts` | The event, timeline, session, package and content-answer contracts, and their checks. |
| `store/reduce.ts`, `store/replay.ts`                                    | The reduction of events into panel state, and incremental replay with checkpoints.    |
| `text/lines.ts`                                                         | One log line per event, in the Station's own words.                                   |
| `replay/composition.ts`, `Composition.tsx`, `TransportBar.tsx`          | What a trace was made of; the replay transport.                                       |
| `panels/*`                                                              | Signals, Listening log, Memory map, Sound player, Memory browser, Header, Footer.     |
| `graph/layout.ts`, `audio/Waveform.tsx`, `ui/format.ts`, `framing.ts`   | Layout, waveform, formatting and the optional framing.                                |
| `audio/player.ts`, `audio/policy.ts`                                    | One audio element, visible failures, and which sounds a sharing setting admits.       |
| `sources/package.ts`                                                    | Opening a digest-verified package: the model for reading an exported session offline. |
| `station.css`                                                           | The panels' styles, scoped under `.station`, with the Station's variable names.       |

## Left behind: everything that talks to Khipu

- `sources/live.ts`, `sources/disclosure.ts`, `sources/history.ts`;
- the live requests in `content/content.ts`, and `fetchAudio` and `khipuAudio` in
  `audio/playback.ts`;
- `khipuJson` and `routes` in `sources/khipu.ts`, which an embedding must never call. It takes
  only `bounded()` and `deadline()` for bounded reads;
- everything outside this directory: `../StationPage.tsx`, `../stationRoutes.ts` and
  `../playbackState.ts` are Khipu's own and AGPL.

An embedding that reads only exported files has no hello, no lease and no owner to ask. It uses
`ContentStore` in its offline form (`new ContentStore(undefined, reason)` primed from the export)
and an `AudioBackend` that verifies each file against its digest, as `sources/package.ts` does.
The playback gate follows a host: Khipu attaches its playback session (`gate.attach`, `gate.set`),
and an embedding either attaches a grant of its own or opens the gate for good, as the reader does
for files it has verified.

## Interfaces to keep stable

- `reduceEvents`, `applyEvent`, `StationState` and `ReplayReducer` (`store/`).
- `logLines` (`text/lines.ts`) and `compose` (`replay/composition.ts`).
- The panel props: `state`, `content`, `sharing`, `inputs`, `compact`, and the
  `AudioBackendContext` they read; `CompositionPanel`'s `timeline` and `open`.
- `readContentAnswer` and `referenceKey` (`contracts/content.ts`), `validateTimeline`,
  `validateSessions` and `validateManifest`.
- `PlaybackGate` (`attach`, `set`, `hosted`, `enable`, `disable`) and `Header`'s `title`.
- The parity fixtures: Khipu's synthetic ones in `docs/contracts/station/fixtures/`, which
  `scripts/refresh_station_fixtures.py` regenerates, and the sanitized retained one in
  `tests/fixtures/station/`. Khipu's `tests/station-parity.test.ts` reads them, and an embedding's
  copy is tested against the same files.

A change to any of these is one the embedding must pick up. Record it in the commit message and
in `ORIGIN.md`'s list of changes, so the copy's provenance note can name the Khipu commit it
matches.
