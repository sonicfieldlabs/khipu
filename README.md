# Khipu - Centaur Listening System

Khipu is a listening system that runs on one computer. It hears radio stations, folders of sound
and the computer's own inputs, one thing at a time, in sessions that last for a time, for so many
sounds or until they are stopped. Every listening leaves a record: what was heard, by which
apparatus, what was decided and by whom, what was made from it and what could not be
established. A person directs it from its pages on the computer or from a phone, and an agent
can order listenings through an MCP server, within the switches its owner sets. Khipu runs no
model itself: it coordinates [Oída](https://github.com/sonicfieldlabs/oida) for listening and
reasoning, [GERM](https://github.com/sonicfieldlabs/germ) for generation,
[Akousmata](https://github.com/sonicfieldlabs/akousmata) for sonic memory and
[Cosmoaudition](https://github.com/sonicfieldlabs/cosmoaudition) for observations.

A [khipu](https://en.wikipedia.org/wiki/Quipu) is an Andean recording device: knotted cords
whose knots hold records, kept and read by the khipu keepers. Khipu keeps listening traces the
same way, as records that can be read again in the order they were made.

## What it does

- **Sessions** ([contract](docs/contracts/listening-sessions/README.md)). A typed order says what
  to hear (stations, pools, inputs, in any mix), how (a preset, a model, a decider) and for how
  long: a time, so many sounds, until stopped, or a minute every so often. A session is
  previewed before it starts, always ends in a said state, and keeps every move.
- **The line** ([contract](docs/contracts/line/README.md)). Everything that is to be heard waits
  in one line: listenings and sessions. Khipu hears one thing at a time; a running session gives
  way at its next boundary, never in the middle of a listening. "Next" and "skip" are the
  owner's.
- **Sources and their terms.** A registry of 107 radio sources, each with its terms and rights
  reference; 15 are admitted for capture. Pools are named sets of folders inside allowed roots
  ([contract](docs/contracts/pools/README.md)). The computer's inputs are opened from the
  computer.
- **Recursive listening** ([decisions](docs/contracts/decisions/README.md)). In a session with
  recursion on, a decider (a local planner, AKOÚŌ through Oída, or another provider the owner
  admits) chooses the next move among the moves offered, and every candidate and choice is on the
  record. With recursion off, no model decides. Optionally, an audio decision model (Oída's
  route `auto`, with Qwen-Audio-3.1-Jev-Tiny on this computer) hears each excerpt first and
  chooses its AKOÚŌ route; deciders read what it heard beside the records. Connections · Audio
  decisions turns it on or off, asks one listening in N, or keeps its answers as evidence only.
- **Orders in plain words.** A sentence in Spanish or English is read by the local planner into
  a typed order, which is shown in full; nothing starts until the person confirms it.
- **Agents** ([agent access](docs/contracts/agent-access/README.md), [MCP server](docs/agent-mcp.md)).
  `khipu-mcp` gives an agent a reading profile or a listening profile over fixed tools. The owner
  decides per workspace what an agent may reach; every refusal names its switch.
  [A default listening agent](docs/listening-agent/README.md) shows one way to set one up.
- **The relay** ([contract](docs/contracts/relay/README.md)). A closed session's editorial
  publication can be handed once to a receiver on this computer, narrowed by the relay settings.
  A station's audio never leaves the computer, and a session marked private is never handed.
- **Khipu Remote.** An installable page for a phone on the owner's private network: send a sound
  with its sheet and a note ([arrivals](docs/contracts/arrivals/README.md)), see what is heard,
  see the line and act on it, order a session.
- **Stack, History, Observatory, Monitor.** Stack sets up and runs single listenings, chains,
  loops, swarms and [listening circuits](docs/listening-circuit.md); History keeps the retained
  execution evidence and lineage; Observatory reads current activity through visual lenses;
  Monitor holds transport controls, unresolved work and operational diagnostics.
- **Station** (`/station`): Khipu's own Station page, the Listening Station player. It follows
  what Khipu shares, replays what it retained and controls nothing
  ([contracts](docs/contracts/station/README.md)).
- **Eval** (`/eval`) explores retained receipts and runs controlled conformance campaigns,
  reviews and studies without starting inference on browse ([Eval](docs/benchmark-system/README.md)).
- **Train** (`/train`): local corpus metadata, private sessions, human review and export
  previews, with private payloads on an encrypted volume ([Train](docs/train/README.md)).
- **Inscriptions** ([guide](docs/inscriptions.md)) and [research context](docs/research-context.md):
  text work over retained listenings, with explicit provider choice and retention.

[The listening system](docs/listening-system.md) is the guide to sessions, the line, recursion,
agents, the relay and the phone. [DESIGN.md](DESIGN.md) is how Khipu looks; [views](docs/design.md)
says what each page does.

## Run it

Requires Node 22.12 or later and Python 3.12 or later, with npm and uv.

```sh
npm ci
npm run build
uv sync --locked
uv run --no-sync khipu --store /absolute/path/to/akousmata-store
```

Open http://127.0.0.1:5188. Khipu binds to loopback. Owner services are shown as unavailable
until they are configured: to enable execution, give it explicit loopback owner origins and
`--owner-controls` ([owner integration](docs/owner-integration.md)). This command installs and
starts no model or owner service. The three local dependency wheels are pinned in `vendor/`; the
[package guide](docs/local-packages.md) verifies and installs them, and
`python3 scripts/check_local_packages.py` reports stale metadata before installing.

For several workspaces, supervised owners and verified switching, use the supervised launcher in
[workspaces](docs/workspaces.md) (it serves on 5288 and runs Oída as a stub and GERM as a mock by
default). A phone reaches Khipu only through a private network proxy the operator configures:
pass its exact HTTPS origin with `--tailnet-origin`. Direct LAN or public peers are refused.
Credential, spending and paid-probe changes are accepted only from the computer itself.

`npm run dev` serves the frontend for development. `--public-only` disables the owner controls.
A static `dist/` export is a cached reader, not a live Khipu, and selecting a store does not
publish its records ([public delivery](docs/public-delivery.md)).

## Verify it

```sh
npm run lint                     # TypeScript and Prettier
npm run check:css                # one definition per selector
npm test
npm run build
python3 scripts/audit_dist.py    # no home path, private address, token or canary in the build
uv run --no-sync ruff check src tests scripts
uv run --no-sync ruff format --check src tests scripts
uv run --no-sync pytest -q -n auto     # in parallel; drop -n auto to run in one process
python3 scripts/check_khipu_naming.py
python3 scripts/check_private_source.py
```

Build the frontend before packaging: the wheel includes `dist/`. `scripts/ui_browser_checks.mjs`
and `scripts/media_browser_checks.mjs` check contrast, overflow, focus, zoom, reduced motion and
print on every view against a running Khipu. [Local manual testing](docs/local-manual-testing.md)
lists the checks a person runs; [candidate verification](docs/candidate-verification.md) runs
the whole candidate in a disposable copy (`scripts/check_candidate.py`).

A tagged release is built outside the checkout with
`uv run python scripts/build_khipu_release.py --out /absolute/new/directory`: it refuses a dirty or
untagged checkout, rebuilds both frontends and the Python archives, and writes
`release-manifest.json` and `SHA256SUMS`. It does not push or publish.

## What does not exist yet

Stated so Khipu is not read as claiming more than it does.

- **The listening system is qualified on stubs only.** Sessions, the line, recursion, orders in
  words, agents' sessions and the relay were walked against a stub Oída and a mock GERM, and the
  desk's and the phone's pages were checked in a browser. None of it has run with a listening
  model, on a phone or with a real agent host.
- **Orders in plain words need Oída 0.17.0 or later**, for its direction route (`POST
  /reasoning/workspace/direction`). The local planner has not been run against the decision
  exercises nor the examples of orders in words, so recursion with it is refused until it is
  admitted, and a sentence's reading is unqualified. Recursion with AKOÚŌ against a running Oída
  is unqualified.
- **Audio decisions are tried on a handful of clips.** The audio decision model ran on this kind
  of computer's GPU and answered speech correctly on every clip it was given and the kind of audio
  on most; whether its routes make listenings better, and how many model passes they save, is
  measured per installation before `auto` becomes anyone's default. Its weights are
  CC BY-NC-SA 4.0 and are never shipped with Khipu.
- **A decider sees names.** The moves a decider is offered carry file names and station labels.
  With a decider from another provider, those names leave the computer; see
  [decisions](docs/contracts/decisions/README.md).
- **The relay hands one part, at a session's close.** Parts of a long session and live hand-offs
  are not built, and an input hands no audio. The generation and Discovery switches for agents
  gate no tool yet. Marking and exporting decisions have routes and a small view on Sessions, and
  no phone controls.
- **Khipu Remote is not qualified on a phone.** It was walked in desktop Chrome at phone width
  with a simulated microphone. It needs Khipu running and the computer awake; it records only
  while the page is shown (iOS ends a web page's microphone when the screen locks, and the take
  keeps what came before); a take is kept on the phone in parts and recovered if the page is
  closed, without its last seconds. There is no live phone microphone and no notifications. A
  take's place stays in its arrival's receipt and does not reach the akousma's `location`. A
  compressed arrival (MP4/M4A, WebM, raw AAC) is heard as a decoded window, because Oída's file
  reader does not open those containers.
- **No model runs here.** Khipu installs, loads and serves no model and holds no provider
  credential. Its local-only credential form forwards writes and deletions to Oída's secret store
  and never reads a key back. Saving a key does not enable spending or qualify a deployment.
- **No public deployment.** Loopback only; a private network proxy for the phone.
- **Listening circuits are an API only, and short.** A circuit is started by a request carrying
  `RunOptions.circuit`; no view configures it, and Stack, History, Station and Observatory do not
  draw its moves. A loop ends at 12 steps, a live station that keeps no excerpt cannot be
  re-listened, and one station's failed capture ends the run. Qualified at runtime on 30 October
  2026 for soundings with Small Music and switches between stations; a focused re-listening, a
  declined pass, the Thinking budget, a sounding as sound effects and a reasoner as decider have
  not run on real models.
- **Station sharing is qualified narrowly**: on 23 September 2026, for a Library source,
  MOSS-Audio-4B-Instruct, the rules router and Stable Audio MLX. Radio audio is shared only as a
  local, expiring research sample, never exported. Audiences are local and editorial; no public
  audience exists.
- **Local language-model reasoning is qualified for one deployment**: the local planner
  (Qwen3.5-4B) reasoned and decided on the situated path and, on 25 September 2026, routed and
  answered one inquiry itself, with one visible fallback. That is operational, not semantic,
  qualification. No external language-model provider has been called.
- **Eval runs only a synthetic subject.** Live model execution, a real corpus and human
  calibration are not established ([Eval, view by view](docs/benchmark-system/views.md)).
- **Modulation is control-rate at action boundaries.** No audio-rate modulation, no modulation
  of an owner action already under way, no MIDI, OSC or CV.
- **Reproducibility has one exception.** The same plan and seeds replay identically; a
  Cosmoaudition reading does not, and is marked stale when it cannot be refreshed.
- **Deferred:** HLS and playlists, account and GRIB sources, NSGT/Kymatio and room rendering in
  Khipu (room processing is GERM's), and a further set of local listening models. Record-only ZIP
  imports do not restore spectral objects.
- **Evidence limits.** Screenshots, fixtures and the bundled synthetic example prove presentation
  and interaction only, not neural inference, human hearing, sound quality or device support.

## Documents

[Contracts](docs/contracts.md) · [Architecture](docs/architecture.md) ·
[Workspaces](docs/workspaces.md) · [Operator guide](docs/operator-guide.md) ·
[Storage and recovery](docs/storage-recovery.md) · [Response disclosure](docs/response-disclosure.md) ·
[History pages](docs/history-graph-pages.md) · [Maintained boundaries](docs/architecture-maintenance.md) ·
[Local agent adapter](docs/local-agent-adapter.md) · [Demo provenance](docs/demo.md) ·
[Public journal](docs/public-journal.md) · [Changelog](CHANGELOG.md)

## Naming

Named Khipu on 25 September 2026. It was Telar from 19 to 25 September, the Centaur Listening
Central before that, and the Centaur Listening Station until 14 September 2026. Documents dated
before a rename keep the name they carried, and so do capture attestations already written into
receipts and every `telar/…` or `centaur/…` contract id: a dated record is not rewritten to agree
with a later decision. `telar`, `TELAR_*` and `X-Telar-*` remain accepted spellings. The
repository, the package, the command and Khipu Remote keep the short name. Details:
[naming](docs/naming.md).

## Licence

AGPL-3.0-or-later; see [LICENSE](LICENSE) and [NOTICE](NOTICE). The Station's portable core in
`web/src/station/` is MIT. The owner services are separate works under their own licences. The
radio registry carries no audio; each entry keeps its station's terms, which govern what may be
captured or kept. No listening data ships with Khipu.
