# Khipu architecture

This maintained specification describes source behavior and evidence boundaries.
The source capability catalog at `src/khipu/data/claim-capabilities.json` carries
no historical runtime qualification. Current owner availability and installed
artifacts require separate verification. Compatibility contracts remain stable.

This document is a current-state synthesis of the Station and the local services it
coordinates. It is deliberately more explicit than a product README. It explains
what the Station is, how its pieces fit together, what a listening run actually
does, how model and agent choices are represented, how memory and generation alter
the inquiry, and where the evidence boundary still stops.

The status words in this document have precise meanings:

- **Implemented locally** means the contracts, code paths, and local tests exist in
  the reviewed checkout. It does not by itself mean that a model is installed,
  loaded, or good at a task.
- **Available** means the currently connected owner advertises that it can accept
  the operation. Availability is read from the owner at runtime and can change
  with configuration, credentials, resources, or workspace.
- **Catalogued / unavailable** means the Station can show a deployment and the
  reason it cannot currently be used. A menu row is not a qualification claim.
- **Qualified** means an exact artifact, runtime, input representation, license
  basis, and real fixture path have passed the relevant admission gate.
- **Planned / deferred** means the idea has a documented design or candidate but
  must not be selected as if it were implemented.

The exact current catalog is always the owner response from the active workspace.
This overview explains the stable architecture and the known local ecology; it
does not replace that runtime check.

This overview follows the current supervised workspace implementation. If an
older README paragraph says that the Workspaces page only records a restart
request, use this document and workspaces.md: the current launcher can execute
the detached switch, and the page exposes an explicit Restart Station action.

## 1. What the Station is

Khipu is a local workstation for **operational listening**:
turning a sound, signal, observation, or generated object into a bounded,
repeatable, inspectable inquiry. It gives an operator or an agent a place to:

1. select a source and a precise interval;
2. choose what kind of listening is being requested;
3. choose an available route, modality, model, and specialist evidence;
4. run the listening under source, privacy, resource, and budget gates;
5. retain the resulting account and its provenance;
6. decide whether to listen again, search for a related sound, reason about the
   result, or make a new sonic object;
7. inspect the complete path in operational and historical views.

The Station is not itself an audio model, a cloud account, a general-purpose
proxy, or a second memory store. It is the bounded coordination layer around
those things.

The central distinction is:

**Oída hears. AKOÚŌ structures and routes. Earworm records. Akousmata keeps the
library. GERM cultivates or transforms sound. Cosmoaudition supplies declared
observations. Centaur coordinates the inquiry and makes its evidence path
visible.**

The result is an instrument for asking not only “what is in this recording?” but
also:

- What was actually available to listen to?
- Which slice and representation did each listener receive?
- Was the account measured, inferred, interpreted, speculative, or left
  undetermined?
- Did a later listener hear the same excerpt independently or receive an earlier
  interpretation?
- Was the next action a justified re-listening, a memory search, a discovery,
  or a generation?
- What did the system refuse to hear, retain, reveal, or do?

### 1.1 The three verbs of the Station

The entire system can be understood through three related operations.

#### Listening to signals

A signal can be a file, a retained library sound, a microphone interval, a
bounded radio capture, a designed test signal, or a non-acoustic Cosmoaudition
observation. The Station freezes or resolves the source, chooses an interval,
and asks the relevant owner to produce an attributable account.

Listening is plural by design. DSP measurements, event hypotheses, beat
hypotheses, transcripts, model descriptions, human reports, memory relations,
and contextual interpretations are separate evidence streams.

#### Being modulated by signals

Modulation changes the options of a future operation or whether that operation
is admitted. It can make a loop wait, skip a step, stop, alter its interval,
select a route, choose a model, change a generation parameter, or respond to a
Cosmoaudition value. In the Station this is control-rate modulation at action
boundaries. A listening already in progress does not change halfway through.

Modulation is therefore an operational connection between a source and a
decision. It is not a claim that a physical recording has been modulated, and
it is not an audio-rate synthesis engine.

#### Generating new signals

GERM can make a new sound from a prompt, a listening memory, an audio parent, a
transformation, or a declared synthesis recipe. The new sound receives its own
identity, hashes, job receipt, and lineage. It can then be listened to as a
new subject. It never becomes proof of what caused the parent recording.

These three verbs form an ecosystem:

~~~mermaid
flowchart LR
    source[Source signal or observation] --> select[Source, interval, aperture]
    select --> listen[Oída listening action]
    listen --> evidence[DSP, specialist, model, human, and context evidence]
    evidence --> memory[Akousmata memory and Earworm record]
    memory --> attention[Situated attention decision]
    attention --> relisten[New listening or re-listening]
    attention --> discover[Memory or public discovery]
    attention --> modulate[Modulate the next operation]
    attention --> generate[GERM generation or transformation]
    generate --> child[New generated subject and lineage]
    child --> listen
    evidence --> history[History, Monitor, Observatory]
    generate --> history
~~~

## 2. The conceptual model

### 2.1 A sound is more than a label

The Station inherits AKOÚŌ’s premise that a sound can be approached as several
different kinds of object:

- a time-varying signal that can be measured;
- a perceptual object described by an attributable listener;
- a material event involving vibration, resonance, duration, and propagation;
- a voice, speech, transcript, or paralinguistic event;
- a musical or aesthetic organization of rhythm, pitch, harmony, timbre,
  texture, form, and production;
- an ecological relation among human, nonhuman, weather, habitat, and
  infrastructure;
- an archive, testimony, damaged document, or historical trace;
- a technical and computational object shaped by encoders, datasets, models,
  preprocessing, and labor;
- a cultural or political mediation;
- an accessibility problem involving captions, haptics, hearing norms,
  fatigue, masking, and device access;
- a symbolic, fictional, or speculative world;
- a memory with recurrence, kinship, response, and lineage;
- a generative parent from which later sonic descendants may be made.

The Station does not collapse these into one caption. It lets different
operations contribute different kinds of evidence and carries the boundaries
into the saved record.

### 2.2 Operational listening

Operational listening is listening treated as a bounded, authorized operation.
Every meaningful action has:

- a source identity and source authority;
- a selected interval and source clock;
- a representation or analysis view;
- a listening route and AKOÚŌ modality;
- an apparatus declaration and its limits;
- a model or human participant when applicable;
- a covenant and retention policy;
- a resource and operation budget;
- an explicit action authority;
- a receipt describing what happened;
- a result that can be inspected without rewriting an earlier result.

This makes the system useful for research and agent work. A later agent can
replay the same excerpt with a different method, compare two accounts, or
follow a retained relation without pretending that all outputs are one
objective answer.

### 2.3 Evidence categories

AKOÚŌ’s claim taxonomy is the primary epistemic boundary:

| Category | Meaning in the Station |
| --- | --- |
| **heard** | An attributable human listening report of what was directly present through a declared perceptual aperture. A model caption is never promoted to this category. |
| **measured** | A result from waveform, file, spectrum, metadata, or another declared measuring tool. DSP loudness, band energy, duration, and clipping belong here. |
| **inferred** | A reasoned possibility or deduction grounded in named evidence, such as a model hypothesis or a temporal relation. |
| **interpreted** | A cultural, theoretical, affective, ecological, political, or aesthetic reading. |
| **speculative** | A declared fictional, symbolic, imaginative, or possible-world reading. |
| **undetermined** | A boundary where the available evidence does not support a responsible claim. |

The terms “confidence” and “similarity” do not override this taxonomy.
Uncalibrated confidence remains uncalibrated. A high CLAP cosine score is an
acoustic resemblance hypothesis, not source identification. A model’s fluent
sentence is not a measurement.

### 2.4 Covenant, position, apparatus, and authority

Four things that are often confused are separate:

- **Covenant**: what this listener is allowed or committed to do, retain, or
  reveal.
- **Position**: the relation in which it listens, such as a model inspecting an
  attached file or a human listening to a field recording.
- **Apparatus / aperture**: the channels, bandwidth, preprocessing, temporal
  range, and other openings that were actually available.
- **Claims**: what the evidence supports.

Action authority is separate again. A process may technically be able to run a
generation or send audio to a provider while the current plan does not permit
that action. Closed gates, withheld material, missing apparatus, and unretained
audio are represented as honest absences or route decisions, not silently
filled in.

## 3. System architecture and ownership

The Station is one node in a local stack of cooperating services. Each owner has
an authority boundary; the Station uses fixed, named routes rather than exposing
a generic proxy.

| Component | What it owns | What it does not own |
| --- | --- | --- |
| **Khipu** | UI, shared settings, workspace identity, run/chain/loop/Swarm coordination, modulation plans, operational receipts, History and Observatory projections, private owner routing | Neural inference, canonical memory semantics, provider credentials, generation internals, or public publication |
| **Oída** | Audio capture and decoding, deterministic DSP, audio-model dispatch, route execution, situated policy, provider adapters, listening events, session state, credentials and the Oída budget ledger | The Station UI, the canonical Akousmata library implementation, or unrequested cloud fallback |
| **AKOÚŌ** | Listening vocabulary, route presets, 17 current listening modalities, claim taxonomy, covenants, evidence permissions, temporal listening passes, action authority, and refusal semantics | Audio decoding, model inference, persistent storage, or browser state |
| **Earworm / akousma** | Addressable listening records, Auditum structure, source and model provenance, lineage, disagreement, absences, decisions, revisions, forgetting receipts, and the durable protocol | Route policy and UI |
| **Akousmata** | Searchable local library, accountable record cards, graph/map/timeline/wiki views, human annotations, retrieval, consent, exports, and public projections | Listening or generation |
| **GERM** | Generated audio, transformations, library objects, provider registry, job queue, cancellation, audio lineage, and generation receipts | The listening claim taxonomy or automatic interpretation of an original source |
| **Cosmoaudition** | Live or fixture observations, signal catalog, source clocks, normalization, freshness, MASA records, control frames, optional audio/MIDI/OSC projections in its own system | Acoustic recordings, implicit sonification in Station, or a universal cosmos claim |
| **Listening Stack installer / runtime** | Pinned local packages, worker profiles, artifact manifests, compatibility checks, resource policy, setup, and rollback tooling | User records, provider accounts, or model quality claims |
| **MASA** | The shared matter/observation/sonification record vocabulary used by Cosmoaudition and related services | Station’s run scheduling or the listening account itself |
| **Algophony and ORAM** | Adjacent evaluation, recording, or transformation workflows that can supply or consume stack records | A required dependency of a normal Station listen |

The most important ownership rule is that the Station does not maintain a
second independent model inventory. Its Listening and Modulation catalogs are
assembled from Oída’s owner capabilities. A model selector is valid only when
the owner reports the exact deployment as usable in the current workspace.

### 3.1 Two evidence paths through Oída

Oída supports two honest perception paths:

1. **Oída-owned audio**: Oída receives an accessible local audio path, performs
   its deterministic inspection, and invokes the selected local or configured
   audio-model passes.
2. **Host-supplied perception**: an audio-capable host such as Codex, Hermes, or
   another agent submits a structured host-perception observation. Oída applies
   the same AKOÚŌ evidence, covenant, provenance, and memory rules without
   pretending that Oída itself received the waveform.

The Station normally uses the first path. The second path is relevant when a
separate audio-capable agent is the listener and Oída is the accountable
recording boundary.

## 4. Runtime, workspaces, and locality

### 4.1 Local-first deployment

The Station is designed to run on the operator’s Mac or another explicitly
managed local host. The normal service binds to loopback. A Tailscale Serve
proxy can make the exact HTTPS Tailnet origin reachable from another device when
the operator configures it. The Station does not publish a public service.

Owner origins are configured explicitly and are restricted to accepted local
authorities. The fixed action router rejects foreign origins, redirects,
unknown actions, oversized messages, and arbitrary owner paths. Credential
writes, trial-budget changes, and paid audio probes remain loopback-only even
when the dashboard is being viewed through Tailnet.

Typical development requirements are Node 22.12 or newer, Python 3.12 or
newer, npm, uv, and the local owner checkouts. A simple legacy startup is:

~~~sh
npm ci
npm run build
uv sync --locked
uv run --no-sync legacy application --store /absolute/path/to/akousmata-store
~~~

That form is useful for a single store but has reduced isolation. The preferred
development path is the supervised workspace launcher described below.

With a private launcher configuration, the usual lifecycle commands are:

~~~sh
python3 scripts/stack.py --config /private/path/stack.toml status
python3 scripts/stack.py --config /private/path/stack.toml start --workspace testing
python3 scripts/stack.py --config /private/path/stack.toml switch manual
python3 scripts/stack.py --config /private/path/stack.toml stop
~~~

The launcher configuration names the Station, Oída, Akousmata, and GERM
checkouts and their private roots. It is kept outside the repository when it
contains machine-specific paths. The default development profile uses Oída
stub and GERM mock owners so the UI and coordination contracts can be tested
without downloading or calling a model.

### 4.2 Workspace identity

A workspace is a private context with isolated:

- Station coordination state;
- Akousmata records and indexes;
- Oída data, retained audio, and listening state;
- GERM output and lineage;
- discovery and situated-reasoning journals;
- generation and research jobs keyed to the immutable workspace ID.

The editable slug and display name are labels. The immutable workspace ID is
the authority boundary.

Every supervised owner process receives:

- a workspace ID;
- a process generation;
- an owner-derived binding token;
- effective data and audio roots.

Every mutating browser request carries the expected workspace and generation.
Station rejects stale tabs. Oída, GERM, and Akousmata verify their binding
before a write. A process that returns HTTP but reports the wrong identity is
not accepted as a live owner.

The paid cloud-trial directory is intentionally global across workspaces. This
prevents a workspace switch from resetting or bypassing the aggregate budget.

### 4.3 Opening a workspace and restarting

The Workspaces page supports Testing, Manual, and operator-created contexts.
Opening a different workspace in supervised mode:

1. writes a pending workspace request;
2. asks the detached launcher to perform one switch;
3. acquires a cross-process switch lease;
4. refuses if another switch or unsettled lifecycle operation is active;
5. stops only the children owned by the current generation;
6. starts the requested owner set with the target workspace identity;
7. verifies every owner identity, root fingerprint, and expected generation;
8. publishes the new active generation only after all bindings match;
9. causes the browser to reload when it observes the new generation.

The page also exposes **Restart Station**. That is an explicit restart of the
current workspace, useful after a configuration or owner change. It follows the
same generation and binding checks. A failed start leaves a pending receipt and
attempts to restore the last verified generation. If the launcher is unavailable,
the page explains that a manual launcher action is required; it does not claim
that a restart occurred.

This lifecycle is why opening a workspace can load its complete context without
mixing records or model state from another workspace.

### 4.4 Storage and process safety

The launcher binds process receipts to PID, start token, and command identity.
Stop will not kill a reused PID or an unrelated process. SQLite stores are read
with bounded, read-only access when a summary is requested. Missing, locked,
corrupt, busy, and unsupported stores are different states; a missing store is
not shown as an empty library.

The shared heavy-operation lease is an OS file lock used by managed local
workers. It covers heavy MOSS, CLAP, generation, and other admitted model work
at the owner boundary. It is not a complete physical-memory reservation and
does not control unmanaged Ollama, remote CUDA, or cloud processes.

## 5. The Station application

The application has a single Stack workspace with shared settings and separate
operational views. Navigating between sections does not discard an in-flight
request or reset source selections.

### 5.1 Run group

The Run group determines how work is coordinated:

- **Quick Setup**: one explicit listening action with optional reasoning or
  generation.
- **Discovery**: bounded search and optional listening of newly found sounds.
- **Chain**: a finite ordered list of steps executed once.
- **Loop**: a bounded cycle of steps with attention, no-progress, time, and
  operation limits.
- **Swarm**: up to three independently configured bounded trajectories.
- **Modulation**: the control-signal rack used by a Loop or Swarm plan.

The global Run button acts on the selected target. The interface shows the
reason a run is blocked before any owner call is attempted.

### 5.2 Stack group

The Stack group is the instrument itself:

- **Signals** prepares and monitors sources.
- **Listening** performs an explicit Oída listening action.
- **LISTENING.md** shows and edits this workspace's listening identity. Oída
  owns the file; the Central edits it through the owner route and never writes
  it directly, and shows a read-only mirror when Oída is unreachable.
- **Acoustics** declares and previews aperture and analysis-view requests.
- **Memory** reads retained Akousmata records and acoustic retrieval.
- **Reasoning** configures situated attention and provider-backed decisions.
- **Generation** requests new sound or transformations through GERM.

The same shared settings are edited from Quick Setup and the corresponding
sections. A saved configuration snapshot includes source, chain, loop, Swarm,
Discovery, aperture, generation, reasoning, and modulation state.

### 5.3 Monitor, History, Observatory, and Workspaces

- **Monitor** is live operational telemetry: transport, unresolved work, run
  stages, agent queues, model activity, modulation events, capture admission,
  diagnostics, and explicit probes.
- **History** is the retained archive of execution receipts, records, paths,
  programs, Swarms, Discovery runs, generation jobs, and cached snapshots.
- **Observatory** is a bounded visual projection of the current field. It
  renders explicit relations, trajectories, shared analyses, attention paths,
  generated lineage, and absences. Its positions and edges are interpretive or
  recorded relationships, not measured semantic distance.
- **Workspaces** is the lifecycle surface for context isolation, opening,
  archiving, adoption, and supervised restart.

Monitor and Observatory poll only while their views are visible. History loads
full detail on selection rather than transporting the entire archive on every
refresh.

### 5.4 Private API map

The browser uses a fixed same-origin action surface. The important route
families are:

| Route family | Purpose |
| --- | --- |
| /runtime.json, /api/status | Runtime identity, workspace generation, mode, and service status |
| /api/owner/capabilities | Connected owner names and public/private execution state |
| /api/owner/sources | File uploads, folders, radio directory, registered captures, Mac inputs, system output, Library, and Cosmoaudition choices |
| /api/owner/listening | Current Oída listening catalog and explicit listening action |
| /api/owner/acoustics | Aperture catalog, preview, acoustic status, and versioned aperture operations |
| /api/owner/control | One-off Run state, start, stop, reconcile, details, and presets |
| /api/owner/programs | Chain, Loop, role recipes, Swarm, interventions, and program state |
| /api/owner/discovery | Bounded search, import, listen, pause, resume, stop, discard, and restore |
| /api/owner/modulation | Source/destination catalog, pure preview, saved plans, validation, and live modulation state |
| /api/owner/memory | Private Akousmata record list, detail, and hash-verified export |
| /api/owner/reasoning | Providers, models, situated configuration, chains, comparisons, synthesis, budgets, and guarded probes |
| /api/owner/generation | GERM capabilities, Library, memory context, render jobs, simulated/spectral operations, and research artifacts |
| /api/owner/history | Executions, records, programs, Swarms, Discovery paths, attention paths, and cached snapshots |
| /api/owner/observatory | Bounded visual projection of current recorded activity and evidence relations |
| /api/owner/monitoring | Shared operational feed, diagnostics, capture admission, and capability checks |
| /api/owner/workspaces | List, create, rename, archive, open, and supervised restart |

There is no generic operation endpoint that accepts an arbitrary owner path.
Each route is bounded and checks the same-origin, workspace, generation, and
owner-binding rules appropriate to its action.

## 6. Inputs and source types

### 6.1 Audio files

Files can be uploaded from the browser or selected from explicit local folder
roots. Uploads are bounded (up to twelve browser items, 64 MiB each in the
shared UI), decoded through Oída, and kept local. The original file is never
rewritten by a listening pass.

A file selection can carry:

- path or content identity;
- label and source authority;
- start offset;
- requested duration;
- expected SHA-256;
- folder-sweep membership;
- aperture and retention request.

Folder sweeps freeze a bounded, indexed member before listening. The sweep
receipt records the indexed ID, hash, actual duration, selected member, and
window. A changed or unavailable file fails rather than silently substituting a
different path.

### 6.2 Akousmata / GERM Library

Library sounds are selected by stable content identity. Station resolves them
through GERM, receives the authoritative path and sound ID, and then sends the
resolved file through Oída. Callers cannot supply an arbitrary GERM path.

A library selection may be used for:

- a new listening;
- a re-listening sequence;
- CLAP sound-to-sound retrieval;
- a generation parent;
- a generated-output review;
- a Swarm starting subject.

The source record, parent sound, selected interval, and generated descendants
remain distinct.

### 6.3 World radio

The radio catalog is searchable and grouped by region. Preview is a separate,
bounded public fetcher and is not a listening action. A Station listening run
can use a radio station only after it resolves the directory entry to a
configured or explicitly registered Oída capture source.

The capture boundary enforces:

- public-DNS and redirect checks;
- bounded bytes, time, and concurrent previews;
- the station’s configured maximum capture duration;
- rights and consent references for registration;
- temporary-only retention when the source is not allowed to persist audio.

Unknown, stale, or unregistered links do not become a live source merely because
they appear in search results.

### 6.4 Mac microphone and system output

Signals enumerates audio inputs on the Mac running Oída. Opening an input starts
the existing Oída LiveManager session; it does not automatically listen. The
session maintains bounded native WAV chunks and a ring buffer, with a maximum
historical microphone window of twenty seconds in the Station path.

A listening request can ask for:

- the latest available past interval;
- an explicit historical interval in the active capture session;
- a future bounded capture for a supported radio or input route.

Expired, future, or missing ring intervals are refused. Newer audio is never
substituted for a requested past interval. System output is treated more
restrictively: it is temporary-only in the Station path and cannot retain
selected long-lived views.

Reported sample rate and channel count come from the captured WAV metadata.
They do not prove a calibrated transducer bandwidth or a human-accessible
acoustic aperture.

### 6.5 Cosmoaudition signals

Cosmoaudition supplies observations such as solar wind, magnetic field, K-index,
close approaches, fireballs, and other declared environmental or computational
signals. The Station preserves:

- live versus fixture mode;
- source units;
- observation timestamp and source clock;
- provider or fixture attribution;
- freshness and stale state;
- missing values;
- normalization and signal-catalog identity.

Cosmoaudition values are not audio recordings. The Cosmic source path is an
observation intake and cannot be sent to an audio model as if it were a
waveform. If a later operation sonifies an observation, the original units,
transformation, clock, and generated-audio lineage are retained, and the result
is a new derived sound rather than acoustic evidence about the provider.

### 6.6 Designed and simulated signals

GERM and Station support bounded simulated sources and spectral test signals for
technical verification. These are useful for checking windows, hashes, timing,
modulation, transforms, and receipts. They are not environmental ground truth,
human hearing evidence, or a quality benchmark.

## 7. What a listening run does

The following is the complete conceptual and technical path for an explicit
Listening action.

### Step 1: Select a workspace and source

The operator opens a verified workspace and selects a file, Library sound,
radio, Mac input, cosmic signal, or simulated source. The Signals panel may
preview or monitor the source, but opening Signals alone never dispatches a
model, captures a listening window, or writes memory.

### Step 2: Define the window

The request chooses an offset and duration. Single requests are bounded to at
most sixty seconds. The default dashboard excerpt is ten seconds. File and
Library sources can use longer windows within the current owner limits; radio,
microphone, and specialist limits can narrow them further.

For a program, the window can be:

- **fixed**: use the stated duration;
- **range**: choose a seeded duration at each admitted boundary;
- **listener_decides**: permit a bounded situated rule to choose a duration
  inside the offered range.

The actual decoded or captured duration returned by the owner is authoritative.
The requested duration is not reported as if it were the delivered excerpt.

### Step 3: Choose the listening route

The route preset determines the broad work:

| Route | Typical purpose |
| --- | --- |
| **basic / general** | One ordinary caption or broad perception pass |
| **signal** | Deterministic signal inspection without a semantic MOSS pass |
| **field** | Environmental or soundscape-oriented listening |
| **music** | Musical and acoustic organization |
| **voice** | Speech, voice, and paralinguistic work |
| **recall** | Read-only comparison with retained memory |
| **remember** | Listening plus explicit registration in the shared Akousmata store |
| **deep** | A larger bounded report over the selected evidence paths |

The route is not the same thing as the AKOÚŌ modality or the model. It is a
recipe and permission surface.

### Step 4: Choose a modality

The AKOÚŌ modality states the interpretive function. Current Station catalogs
include:

- agent-native listening;
- signal-inspection listening;
- acoulogical-object listening;
- embodied-affective listening;
- transductive-media listening;
- corpus listening;
- forensic-archival listening;
- ecological-posthuman listening;
- critical-political listening;
- musical-aesthetic listening;
- symbolic-fictional listening;
- audiovisual-scenic listening;
- voice-speech listening;
- accessibility-normative listening;
- material-event listening;
- memory-lineage listening;
- sovereign listening.

These are structured ways of attending, not seventeen different capture
devices or seventeen neural architectures. The route’s evidence permissions
and the selected owner capabilities still govern what can be executed.

### Step 5: Select a model or leave the path model-free

The selector distinguishes:

- the legacy local selector, model_id;
- the strict additive selector, audio_model, containing provider ID, exact
  model ID, and deployment ID.

An exact deployment is selected within the request context. Station does not
mutate Oída’s global role assignments and does not silently substitute another
deployment when the requested one is unavailable.

The Signal route can remain DSP-only. A model is not required for every listen.

### Step 6: Add specialist evidence

The request can independently enable:

- event hypotheses, tag_events;
- beat and downbeat hypotheses, track_beats;
- transcription, transcribe;
- Silero speech gating;
- Qwen ASR language hint;
- optional word alignment.

Specialists receive the same authorized excerpt or an explicitly declared
derived view. Their outputs are separate evidence lanes. If a specialist fails,
valid DSP or other successful lanes remain inspectable and the failure is
retained.

### Step 7: Declare acoustics and retention

An optional aperture request uses the
listeningstack/aperture-request/v1 contract. It can choose:

- human reference;
- Centaur;
- Beyond the human reference;
- requested frequency bands;
- complex STFT, NSGT, or scattering views;
- an explicit derivative-retention grant and expiry.

The preview reads owner capabilities only. It does not capture audio, load a
model, or write memory. Oída rechecks the request before acquisition and before
retention. The current local runtime exposes complex STFT as available when
audio retention and derivative permission are granted; NSGT and scattering
remain unavailable unless their optional workers are provisioned and qualified.

An acoustic request is a request about what to analyze. It does not itself prove
that a microphone, transducer, model, or human can access every requested band.

Retention is a three-mode choice made in the same step, and the resolved mode is
recorded with the run:

- **preserve**, the default, promotes admitted audio to a durable Library clip
  where the source permits it;
- **temporary buffer** holds working bytes for a declared lifetime. The lifetime
  is the Central's own policy and no owner enforces it, so the interface labels
  it declared rather than enforced;
- **do not preserve** means honest temporary processing, not RAM-only operation.
  Cleanup is reported only where Oída confirms it and reads unverified otherwise.

A source may constrain the choice. A public radio source registered with
`retention: temp_only` cannot be preserved, and the refusal states that reason
rather than silently downgrading the request.

### Step 8: Flush shared settings and preflight

Before a manual or programmatic run, Station flushes pending reasoning settings
and asks Oída for the current listening options. It validates:

- source availability and source permissions;
- route and modality availability;
- exact model/deployment availability;
- specialist support and duration limits;
- aperture contract and view status;
- audio retention, covenant, and source territory;
- generation permission where applicable;
- current workspace owner identity.

A follow-up sequence is validated as a whole before capture. This prevents a
first pass from being accepted only to discover halfway through that a later
pass has no valid model.

### Step 9: Admit the operation

Station obtains a listening slot and writes an operation/admission receipt.
Oída applies its own input, covenant, retention, and external-audio gates.
Cloud requests additionally pass the global trial ledger. Local heavy workers
use the shared resource lease. Budget counters count admitted operations; local
CPU time is not a monetary invoice.

The request receives a stable operation ID. Stop and cancellation checks happen
before dispatch and at bounded owner checkpoints.

### Step 10: Resolve or capture the source

The route then diverges:

- **File**: Oída decodes the selected path and listens to the bounded window.
- **Library / simulated**: GERM resolves the content identity and Station turns
  the authoritative path into a file request, preserving parent identity.
- **Radio**: Oída captures a future bounded window from a registered source.
- **Microphone**: Oída extracts a past interval from the active ring or capture
  session, bounded by the actual retained interval.
- **Cosmic**: Station polls Cosmoaudition and returns an observation record; no
  audio capture or model dispatch occurs.

For retained file or Library re-listening, Station and Oída verify the content
hash before analysis and after extraction. A changed or unverifiable source
fails instead of being treated as the same sound.

### Step 11: Run deterministic and model passes

Oída performs one deterministic inspection of the authorized view and then
dispatches the passes required by the route:

- waveform and duration facts;
- loudness, RMS, crest, clipping, zero crossings, spectral statistics,
  band energy, onset and stereo measurements;
- event classifier hypotheses;
- beat/downbeat hypotheses;
- ASR and optional alignment;
- MOSS or another admitted native audio model;
- a host-supplied audio perception report, when that path was chosen.

Each result records the view, interval, transformations, producing deployment,
revision, task settings, uncertainty, and artifact references.

### Step 12: Write the accountable record

Oída returns an immutable listening event with an AKOÚŌ listening context and,
when requested and permitted, writes an Auditum to Akousmata. The record keeps
machine, human, and decision-only accounts distinct. A successful machine
listening does not become a human heard claim. A refusal before capture does not
become an empty listening event; it becomes an explicit route-outcome decision
and may become a decision-only memory only when requested.

The Station receives a summary plus the record reference. The complete owner
record remains available through the Memory detail route.

### Step 13: Run situated follow-up when enabled

If the reasoning policy is enabled, Station starts or updates a situated
attention chain anchored to the new record. It may remain a single decision, or
it may be authorized to:

- re-listen to the retained excerpt;
- choose a new interval inside the retained excerpt;
- request a specialist lane;
- continue a bounded chain;
- branch into Discovery;
- search acoustic memory;
- request a permitted GERM generation;
- review one generated descendant.

The decision stores citations and a concise explanation. It does not store
private chain-of-thought, and it does not rewrite the original Auditum.

### Step 14: Expose the result

Monitor shows live stages and resource state. The Run result shows the
operation, source, record, reasoning, generation jobs, and specialist lanes.
Memory opens the canonical record. History exposes the full execution and
lineage. Observatory adds only recorded or clearly marked derived relations.

### Step 15: Settle, stop, or retain uncertainty

When the owner settles, Station records the terminal status and releases
in-memory worker handles. An admitted owner operation can finish saving after
the browser closes or a stop is requested. An ambiguous remote outcome is
retained as unresolved; it is not automatically retried or released.

## Agents, workers, and authority

The word “agent” names several different things in this system. They are not
interchangeable:

| Actor | Function | Evidence or action boundary |
| --- | --- | --- |
| **Human operator** | Chooses the workspace, source, method, permissions, budgets, and whether to start work | Can grant or withhold action authority; a human claim is heard only when explicitly attributable |
| **Station coordinator** | Validates settings, acquires lifecycle/resource slots, calls fixed owner routes, persists execution receipts, and exposes controls | Does not hear, interpret the waveform, own credentials, or decide that two reports agree |
| **Oída listening agent** | Runs deterministic DSP, local audio-model passes, capture, route execution, and accountable listening-event construction | Produces measured and model evidence under AKOÚŌ; it cannot turn model text into heard or measured claims |
| **AKOÚŌ router** | Selects or validates listening modes, presets, claim permissions, covenants, temporal passes, and route decisions | Defines semantic and ethical constraints; it does not perform inference or persist records |
| **Situated reasoner / planner** | Reads typed evidence and chooses a bounded next move such as re-listen, discover, retrieve, generate, or stop | Receives evidence references and permitted context; it cannot rewrite the anchored Auditum |
| **Discovery planner** | Searches bounded local/public catalogs, ranks candidates, and records source trails | Search metadata is not auditory evidence; listening remains an explicit admitted action |
| **Swarm agent** | One bounded Plan with its own route, modality, model, attention, budget, territory, and optional generation | Has an independent trajectory and receipt; shared computation is marked as reuse |
| **Specialist worker** | EfficientAT, Beat This!, CLAP, ASR, VAD, alignment, Basic Pitch, RAVE, or another task-specific process | Produces task-specific evidence or an artifact with its own deployment and limits |
| **GERM provider worker** | Executes a generation or transformation job, writes audio, and records lineage | Creates a new sonic subject; its output is not source corroboration |
| **Cosmoaudition scheduler** | Fetches or replays declared observations and manages cadence, freshness, normalization, and control frames | Supplies observations and control values, not implicit audio or physical truth |
| **External host agent** | A separately audio-capable host can submit host-perception data through Oída | Oída records the host and apparatus; it does not claim that Oída itself received the waveform |

The Station coordinates these actors but does not merge their authorities. An
agent may select the next operation, but the owner that performs that operation
still enforces its own source, covenant, retention, and capability gates.

## 8. Model and listening ecology

The Station’s model ecology has two layers:

1. **A local, tested ecology** of complementary listeners.
2. **A broader catalog and cloud trial path** that is available only after exact
   credentials, provider, deployment, input, budget, and quality qualification.

### 8.1 Broad local listening

The foundational audio listener is MOSS-Audio:

- **MOSS-Audio 4B Instruct**: faster broad perception, captions, transcription,
  and event-oriented reports.
- **MOSS-Audio 4B Thinking**: slower reasoning-oriented listening for deeper QA,
  music, and targeted re-listening.
- **MOSS-Audio 8B Instruct / Thinking**: catalogued for a dedicated Linux/CUDA
  host, but not a promise that the current Mac can run them.

The model catalog may show the 4B checkpoints as installed or detected while
the active workspace still reports them unavailable, for example when the
supervised profile is Oída stub or when the model runtime is not warmed. The
owner response, not the display name, decides whether a request can run.

### 8.2 Differentiated local evidence

The local ecology adds complementary listeners instead of many interchangeable
captions.

| Capability | Local role | Current status |
| --- | --- | --- |
| Deterministic DSP | Duration, levels, spectral and stereo measurements | Core and model-free |
| EfficientAT | Environmental event hypotheses and temporal changes | Local deployment, bounded CPU worker |
| Beat This! | Beat/downbeat hypotheses for suitable musical material | Local deployment, bounded CPU worker |
| CLAP / larger_clap_general | Acoustic sound-to-sound and text-to-sound retrieval | Local index and explicit backfill |
| Qwen3-ASR 0.6B | Dedicated speech transcription | Optional isolated local worker |
| Silero VAD | Speech interval proposal for the ASR branch | Accessory; never a global speech gate |
| Qwen ForcedAligner | Word timing hypotheses | Optional; failure leaves transcript visible |
| Qwen3.5-4B local planner | Situated decision over typed observations | Available only after exact owner admission |
| SmolLM3-3B local planner | Comparison candidate | Unavailable unless owner admission explicitly enables it |
| CPU synthesis family | Additive, chirp, band-noise, FM, pulse, physical-string | GERM local generation routes |
| Stable Audio 3 MLX | Prompt, variation, inpaint, continuation | Owner availability is dynamic; local path is supported |
| ACE-Step 1.5 Turbo | New generation family | Contract and local checks; current provisioning must be checked |
| RAVE IIL guitar | Bounded latent transformation | Research profile, noncommercial |
| Basic Pitch | Pitch and note hypotheses plus MIDI | Research profile |

These listeners answer different questions. EfficientAT event hypotheses do not
replace MOSS interpretation. CLAP resemblance does not identify a source.
Basic Pitch does not produce a complete score. RAVE creates a derivative; it
does not measure the original.

### 8.3 Managed cloud candidates

Khipu's model-listening contracts add strict application contracts, per-request
selectors, re-listening rows, a conservative budget ledger, and guarded
provider adapters. The current catalog includes rows for:

- Gemini 3.5 Flash-Lite;
- Gemini 3.8 Flash;
- Gemini 3.1 Pro Preview;
- Gemini 3.5 Flash;
- Qwen3.5-Omni Flash;
- Qwen3.5-Omni Plus;
- Qwen3-Omni Flash.

The intended use is complementary:

- **Gemini Flash-Lite** for economical general audio observations;
- **Gemini Flash** for escalation;
- **Gemini Pro Preview** for a difficult second opinion or reasoning-heavy
  check;
- **Qwen Omni Flash** for an independent general sound, speech, and music
  interpretation;
- **Qwen Omni Plus** only when the evaluation demonstrates that its extra cost
  is useful.

The catalog rows are not live qualification. In the current safe local state,
cloud listening is disabled, external audio is denied by default, and no paid
call can be admitted. Provider credentials and an exact regional endpoint
must be installed in Oída’s private credential/configuration store before an
authorized trial.

The selected first cloud trial has a **five-dollar total ceiling**. That ceiling
is shared across providers, retries, probes, and comparison/synthesis work.
Reservations use a conservative bound for duration, prompt/context text, and
output tokens. Pricing is pinned into each reservation. Submitted or ambiguous
calls remain held rather than being silently retried or refunded.

### 8.4 Specialist candidates that remain gated

The catalog also records candidates such as:

- MOSS-Music 8B Instruct and Thinking;
- Step-Audio 2 mini and mini Think;
- Step-Audio 2 full cloud route;
- Groq Whisper Large v3 Turbo;
- MiDashengLM;
- MiMo-Audio;
- Qwen3-Omni local-host variants;
- Gemma audio-capable local variants;
- Mellow and other experimental bridges.

These entries remain unavailable until the exact adapter or worker, revision,
input representation, license, resource profile, and real fixture inference
have passed admission. MOSS-Music, Step, and Groq are not interchangeable with
the already tested MOSS, DSP, CLAP, or ASR paths.

### 8.5 Model choice is local to an operation

A model selection in a Station request is not a global “make this model the
ear” switch. It pins the model for that request or sequence. Global Oída role
assignments, model residency, and provider settings remain owner state.

The Station records both:

- **requested identity**: what the operator chose;
- **actual identity**: what the owner says it ran.

Strict selection rejects a mismatch. There is no silent fallback from a selected
cloud model to a local model or from one deployment to another.

## 9. Several listenings and the comparative loop

### 9.1 Ordered listening sequences

A sequence contains one initial listening plus at most seven ordered
re-listenings, for a maximum of eight passes. Each row contains:

- a stable step ID;
- exact provider/model/deployment;
- route preset;
- AKOÚŌ modality;
- focus question;
- independent or informed context policy;
- references to earlier retained steps when informed;
- the same immutable source excerpt.

The sequence validator rejects duplicate IDs, forward references, contradictory
context declarations, unknown routes, unavailable deployments, oversize
sequences, and invalid source hashes.

### 9.2 Independent versus informed

An **independent** pass receives the frozen excerpt and its own instructions but
not the earlier report text. It is useful when asking whether another listener
notices the same features without being led by the first account.

An **informed** pass receives explicitly permitted, covenant-filtered earlier
accounts as prior interpretation. It can test, refine, contest, or extend the
earlier account, but its report is not independent corroboration.

Both contexts are valuable. The system retains which one occurred so an agent
does not later describe an informed pass as a fresh witness.

### 9.3 Source freezing

Comparative re-listening resolves the original retained asset through GERM,
calculates its current SHA-256, reads the decoded duration, and uses the same
excerpt at the same offset for every pass. Oída checks the hash before analysis
and after extraction.

Live microphone and radio sources cannot be re-captured and relabeled as a
re-listening to the same event. If the original excerpt was not retained or the
ring interval expired, the sequence reports that absence.

### 9.4 Comparison and synthesis

The comparison layer aggregates actual retained reports and preserves:

- source and interval identity;
- model and route provenance;
- context policy;
- successful, missing, withheld, failed, and uncertain accounts;
- explicit findings and their citations.

It does not infer agreement from similar labels, shared source identity, or a
model family. It does not vote. A synthesis is a local report comparison, not a
majority verdict and not an acoustic adjudication.

An example sequence is:

1. MOSS-Audio Instruct, independent, broad field route;
2. Gemini Flash-Lite, independent, mixed-sound interpretation;
3. Qwen Omni Flash, independent, second general interpretation;
4. Gemini Pro or a local reasoner, informed by the first three, focused on
   disagreements and missing evidence.

The first three accounts remain visible even if the synthesis fails.

## 10. Situated reasoning and attention

Reasoning is a layer over listening evidence. It is not a replacement for the
listening event and does not retroactively change a DSP or model report.

### 10.1 Reasoning inputs

The Station can ask Oída’s situated layer to use:

- the current listening record;
- specialist event, beat, transcript, and alignment evidence;
- related Akousmata Memory;
- an acoustic retrieval result;
- bounded web or Discovery snippets when explicitly enabled;
- the current LISTENING.md identity revision;
- the active Covenant and route permissions;
- the current attention direction.

These contexts are independently switchable. A text reasoner normally receives
typed evidence and references rather than the raw waveform. If it needs a new
acoustic fact, it must request an explicitly authorized listening or specialist
operation.

### 10.2 Attention directions

The current bounded directions are:

- follow patterns;
- seek contrast;
- trace recurrence;
- widen the field.

They select established listening instructions and next-action rules. Freeform
prompts from older chat-oriented paths are retired from the current Station
surface.

The local LISTENING.md document can orient attention, language, and voice. Its
text is not evidence, is not copied into records, and cannot override covenant,
privacy, route, or action authority. A record carries a content-free identity
revision and hash.

### 10.3 Situated decisions

An Oída situated decision records:

- the anchored record and digest;
- provider, model, worker, and evaluation identity;
- evidence references;
- observations, relations, and gaps;
- the selected next move;
- action authority and permission checks;
- a concise explanation and citations.

Possible moves include re-listening, choosing a segment, invoking a specialist,
continuing a chain, searching Discovery, retrieving an acoustic neighbor,
generating a response, or stopping.

The system limits decision steps, branches, re-listenings, generation, source
territory, and time. Invalid planning output receives at most one bounded schema
repair, then a recorded fallback or stop.

## 11. Chain, Loop, and Discovery

### 11.1 Chain

A Chain is a durable ordered program with one execution. It can contain several
listening steps, specialists, reasoning, generation, and explicit references to
earlier results. A Chain cannot use the Loop cycle count.

Each step is saved with its options and later receipt. A failure policy decides
whether the chain stops or skips a failed step; skipped work remains explicit.

### 11.2 Loop

A Loop repeats a bounded plan for a finite number of cycles. Its limits include:

- cycles;
- elapsed time;
- admitted owner operations;
- source territory;
- generation permission;
- no-progress or stagnation rules;
- pause and stop state;
- optional modulation gates and intervals.

The Loop can stop because of a user action, budget exhaustion, a closed
modulation gate, a stop route, expired source, repeated action, no useful new
relation, or resource pressure. A no-progress stop is a conservative
coordination heuristic, not a scientific novelty measurement.

### 11.3 Discovery

Discovery is a bounded acoustic inquiry that can search:

- Internet Archive;
- Wikimedia Commons;
- Radio Browser;
- the public Locustream active-microphone feed;
- bounded wider web results;
- the local GERM/Akousmata library;
- the optional CLAP acoustic index.

It stores candidate attribution, URLs, query trails, import identities,
listening references, failures, and any resulting attention paths.

Discovery does not crawl whole sites. It keeps candidate, byte, duration,
redirect, and search-round bounds. HLS, playlists, DRM, authenticated sources,
and unsafe private-network targets are unavailable. Preview and automatic
listening are off by default. A candidate becomes a listening record only after
the operator or an authorized plan elects to hear it.

CLAP retrieval can add local sound candidates without replacing metadata or web
discovery. Acoustic retrieval and textual retrieval remain separately labeled.
Generated material is excluded from ordinary retrieval unless an explicit
research path includes it.

## 12. Modulation

Modulation is the Station’s control-signal layer. It is a small deterministic
programming environment for deciding what the next admitted operation should be.

### 12.1 Modulation sources

Up to eight sources can be used in a plan:

- **LFO** with six waveforms, phase, period in seconds or steps, and pulse width;
- **seeded Random** with uniform, Gaussian, or walk behavior;
- **Sequencer / Envelope** with a drawn one-to-sixty-four-step sequence,
  optional swing, and once-and-hold interpolation;
- **Cosmic** reading from a Cosmoaudition observation with freshness handling;
- **Function Agent** evaluating a whitelisted arithmetic expression over the
  program’s feedback dictionary.

The Function Agent is called an agent because it is a bounded operator-facing
expression source. It does not call a language model. The retired model-backed
modulator was removed because mapping a few numeric fields through a model
reduced reproducibility and introduced cost without adding a defensible
capability.

### 12.2 Destinations

Routes can control:

- program trigger, stop, skip, and interval;
- Discovery count, direction, and auto-listen;
- source selection and start offset;
- listening route, modality, model, and duration;
- requested aperture mode;
- specialist switches;
- reasoning enablement and attention directions;
- generation enablement, duration, mutation, guidance, steps, seed, and
  direction;
- a limited set of parameters on another modulation source.

Choice destinations are checked against the same owner catalogs used by
preflight. Numeric destinations are clamped to declared ranges. A resolved
option that an owner refuses falls back per field and receives a skipped
receipt; a bad modulation does not erase the whole loop.

### 12.3 Timing and gates

Each loop boundary samples sources after the budget checkpoint and before the
next owner call. The route is applied, a modulation event is recorded, and the
step is admitted with the resulting options.

- A closed trigger gate makes the program wait in heartbeat slices.
- A stop gate ends the program with a recorded stopping reason.
- A skip gate records the step without an owner call.
- An interval gate waits before admission.
- Slew smoothing advances according to the actual elapsed boundary time.

Cosmoaudition failures hold the last known reading as stale when hold is configured,
marked with its original observation age. A fixture reading is never served to a
live mode. In historical Station 0.3.0 code, absent readings with no previous value
relied on an unrouted 0.5 fallback; under the S04 alignment, absent observations
without declared hold produce skipped or refused outputs with no dispatch, rather
than turning into zero or a neutral midpoint.

### 12.4 What modulation is not

Station modulation is not:

- audio-rate modulation;
- MIDI, OSC, or CV input/output in the Station;
- a hidden model call;
- a capture operation;
- a way to change a listening already under way;
- permission to leave the original source territory;
- evidence that an operator heard a generated or modulated output.

The separate Cosmoaudition application has richer control-frame and optional
OSC/MIDI pathways, but those are not silently enabled by a Station modulation
plan.

## 13. The Listening Swarm

A Swarm is an explicit ensemble of up to three bounded Plans. It is not a pile of
parallel captions and it is not consensus by headcount.

### 13.1 Built-in role recipes

The current ecology provides three optional role recipes:

| Role | Shared first step | Focused step |
| --- | --- | --- |
| **Field** | Broad listening over the selected source | Signal measurements and EfficientAT event hypotheses; follows patterns |
| **Archive** | The same broad listening | Reuses the retained observation and searches CLAP for acoustic contrast |
| **Material** | The same broad listening | Signal measurements and Beat This! rhythm hypotheses; may generate and review one response |

The recipes are convenience plans. They do not override the operator’s model,
reasoning, generation, source, or privacy settings without an explicit choice.

### 13.2 Shared analysis and independence

Agents may share one confirmed analysis result when:

- the source is a retained Library or simulated asset;
- the content hash, source configuration, Covenant, owner capabilities, and
  task settings match;
- the result was confirmed and retained;
- the request belongs to the same execution.

The shared-analysis receipt names the producer run, operation, input digest,
reuse key, and the fact that the reuse is not independent corroboration.

An agent can therefore have its own attention decision and later specialist
pass while reusing a common broad analysis. Shared computation reduces cost and
avoids pretending that three agents independently heard one cached result.

### 13.3 Resource and intervention semantics

The three coordinator workers can plan and wait independently, while the Mac’s
shared listening and heavy-generation lanes may serialize actual owner work.
Waiting consumes each agent’s time window. Pause does not hold an unused
resource. An admitted owner action can settle after pause or stop.

Each agent has:

- its own source and plan;
- model, route, modality, and specialists;
- cycles, time, operation budget, territory, and generation permission;
- pause, stop, redirect, and fork controls;
- separate attention path and retained records.

Fork creates a prepared child plan with a parent link. It does not create an
unbounded fourth agent. Monitor, History, and Observatory retain parent/agent
identities and intervention receipts.

### 13.4 Swarm epistemology

The Station preserves:

- different reports;
- reused reports;
- explicit comparisons;
- disagreements and omissions;
- generated-descendant reviews;
- source and memory relations.

It does not infer agreement from identical labels, shared source, shared model
family, or parallel timing. A finding of convergence must cite actual evidence
from distinct accounts. Generated descendants are never counted as independent
corroboration of their source.

## 14. Generation and new sonic material

### 14.1 GERM generation surface

Generation is a private owner route through GERM. The Station reads GERM’s
capability catalog and submits a validated job. The active provider can be
mock, local synthesis, Stable Audio MLX, Stable Audio Python, ACE-Step, or
another explicitly configured provider.

The current generation family includes:

- Stable Audio 3 Small SFX;
- Stable Audio 3 Small Music;
- Stable Audio 3 Medium;
- CPU additive, chirp, band-noise, FM, pulse, and plucked-string synthesis;
- ACE-Step 1.5 Turbo as a gated candidate;
- spectral generation with declared oscillator and analysis limits.

Exact availability depends on the active GERM process. A safe supervisor may
start mock generation while a local MLX or research worker is installed but not
selected.

### 14.2 Generation inputs

The Station exposes shared generation settings for:

- prompt and negative prompt;
- duration, steps, guidance, seed, and direction;
- current listening;
- selected Library parents;
- retained Memory context;
- audio-to-audio variation;
- inpainting interval;
- continuation target;
- model/provider choice.

Memory conditioning retains which records and excerpts influenced the prompt.
Non-audio observations are attributed as data and are not rewritten into an
acoustic claim.

### 14.3 Operations and boundaries

GERM supports:

- new prompt generation;
- variation from one to four selected sounds;
- interval inpainting;
- continuation;
- CPU synthesis;
- spectral audification and frame operations;
- research transformations.

Input and output durations are checked against the actual source. Inpainting
does not promise bit-identical samples outside the requested interval for every
provider. Continuation records the source prefix and target length.

The queue has bounded workers, cancellation, deadlines, and the shared heavy
operation lease. A job can be cancelled safely before or between worker
boundaries; an in-process provider may finish if its upstream runtime cannot
interrupt an already running render. The terminal receipt tells the truth.

### 14.4 Lineage and re-listening

Every generated object has:

- a stable sound ID;
- output hash and duration;
- provider and model identity;
- prompt and conditioning references;
- parent sound or record references;
- generation job and operation receipt;
- any research license/profile restriction.

Listening to a generated sound creates a new Auditum subject. The generated
review can be attached to its parent for navigation, but it cannot confirm an
environmental source claim.

### 14.5 Research instruments

Two explicitly separate research paths exist:

- **RAVE IIL guitar**: a bounded offline latent transformation producing a
  generated derivative, under a noncommercial research profile.
- **Basic Pitch**: pitch/note hypotheses in JSON and MIDI; it does not fabricate
  audio and does not claim to be a complete score.

The original source, transform, symbolic artifact, and generated output stay
distinct in History. Research artifacts require their own exact worker,
checkpoint, license, and evaluation admission.

## 15. Memory, retrieval, and record life cycle

### 15.1 Akousmata as the quiet room

Akousmata is the shared local library. It loads no models and runs no agents. It
provides:

- record cards and full Auditum detail;
- text, source, listener-type, and date filters;
- audio playback with explicit session grants;
- human listening accounts and additive revisions;
- graph, timeline, map, constellation, and wiki navigation;
- acoustic, textual, and measured-feature retrieval;
- consent, rights, forgetting, and export;
- public projections when separately approved.

Oída’s machine listening account and a person’s note remain separate records.
Writing a note does not turn it into a heard claim. Forgetting leaves a
content-free durable absence rather than rewriting history as if it never
existed.

### 15.2 Acoustic memory

The CLAP index is a private Akousmata-owned side index. It stores:

- source and segment identity;
- source SHA-256;
- encoder and revision;
- preprocessing hash;
- dimensions, pooling, and metric;
- embedding vector;
- eligibility and lineage state;
- indexing job and reuse receipt.

Vectors from different encoder spaces are refused even if their dimensions
match. Deleted, restricted, stale, or generated sources are excluded according
to the query policy. Re-indexing is explicit and rebuildable.

The index can answer:

- “find sounds acoustically like this segment”;
- “find local sounds related to this text description”;
- “find a contrast candidate within the retrieved shortlist.”

Contrast means less similar inside a bounded shortlist. It does not mean global
dissimilarity.

### 15.3 Memory retention and export

An explicit Station listening normally asks Oída to retain the canonical record
according to Covenant and source policy. Audio retention is separate from
record retention. Temporary microphone, system-output, and registered-radio
paths can produce a record without granting a durable audio copy.

The Listening section can export selected private Auditum records through
Akousmata’s hash-verified ZIP route. The export carries record JSON and
integrity metadata, not an unbounded audio dump. Public projection is a
separate approval workflow.

## 16. History, Monitor, and Observatory as three different views

### 16.1 Monitor: what is happening

Monitor reads one shared bounded operational feed. It reports:

- transport state and current owner bindings;
- unresolved work;
- active runs, programs, and stages;
- Swarm agent state and queues;
- modulation samples and last applied/refused changes;
- model and generation activity;
- explicit probes and capture admission;
- partial owner failures and stale readings.

The feed refreshes faster during active work and slows while idle. It stops
polling when hidden. A complete Run result is loaded from History when the
operator asks for detail.

### 16.2 History: what happened

History is the durable execution and evidence archive. It indexes:

- standalone runs;
- Chains and Loops;
- Swarms and agent loops;
- Discovery explorations;
- situated attention paths;
- generation and research receipts;
- saved Auditum records;
- cached configuration and signal snapshots.

The merged execution index is a bounded current view across owners, not a
transactionally frozen cross-service snapshot. Partial failures are labeled.
Older records are reached through pagination and owner detail routes.

### 16.3 Observatory: how the field is interpreted

Observatory composes a bounded visual field with six lenses:

- Whole field;
- Signals and listening;
- Memory;
- Attention;
- Sound;
- Evidence.

Explicit source, record, sequence, fork, comparison, execution-order, and
audio-lineage references become solid edges. Every edge also carries a traffic
type, one of audio, context or control, so that reuse of an analysis is visibly
context rather than a second hearing of the sound. Shared labels and other
derived relations are typed interpretive, are visibly distinct, and are hidden
until asked for. A shared source does not make agents agree. A node position is a visualization choice, not a geographic or
semantic measurement.

The projection is intentionally bounded. Full records, raw evidence, and
receipts remain in History and Memory.

## 17. A practical operator walkthrough

### 17.1 Safe local single listen

1. Start the supervised Testing workspace with Oída stub and mock/local owners.
2. Open Stack and choose Signals → Audio files.
3. Upload a short WAV or choose a Library sound.
4. Press Listen through Oída.
5. Keep the Signal route if you want deterministic measurements only.
6. Open Memory to inspect the resulting Auditum and its evidence categories.
7. Open History → Executions to inspect the run receipt.

This is a good first check because it needs no cloud key and no paid call.

### 17.2 Local broad listen with specialists

1. Select an available MOSS deployment from the owner catalog.
2. Choose Field, Music, or Voice as the route.
3. Enable Tag events, Track beats, or Transcribe as appropriate.
4. Set a 10–60 second bounded window.
5. Keep speech VAD on for the transcription branch; leave alignment off until
   the transcript is useful.
6. Run once and inspect each evidence lane separately.
7. Compare actual model and representation receipts before trusting the result.

If the model or specialist is unavailable, the Station explains why instead of
silently selecting a substitute.

### 17.3 Four-pass comparative listening

1. Use a retained Library sound or a file whose bytes will remain available.
2. Create a sequence with one initial row and three follow-up rows.
3. Assign a different route, modality, or model to each row.
4. Mark the first three independent.
5. Give the fourth informed context references only if you want it to examine
   earlier accounts.
6. Run the sequence.
7. Open the comparison manifest in History.
8. Read the individual accounts before reading the synthesis.

This is the intended form for comparing local MOSS with Gemini and Qwen after
the cloud trial is authorized. It is not a vote.

### 17.4 A bounded Loop with modulation

1. Select a retained Library source.
2. Choose Loop and set a small cycle count and operation budget.
3. Add an LFO or seeded random source.
4. Route it to listening duration, route, specialist toggle, or generation
   mutation.
5. Optionally route a Cosmic observation to a program gate.
6. Preview the modulation.
7. Start the Loop and inspect the per-boundary modulation receipts.
8. Stop the Loop and verify that the terminal reason is recorded.

The source and feedback are resampled at boundaries. A route never alters an
operation already running.

### 17.5 Discovery and acoustic memory

1. Open Run → Discovery.
2. Set a direction, sound count, and bounded search budget.
3. Keep automatic listening off while reviewing candidates.
4. Enable local acoustic retrieval only when the CLAP index contains eligible
   source segments.
5. Import or listen to a selected candidate explicitly.
6. Follow its History and Memory links.

Discovery preserves source URLs, attribution, license text, retrieval time,
excerpt hash, search trail, and failure. It does not treat search metadata as
auditory evidence.

### 17.6 Swarm inquiry

1. In Signals → Swarm, prepare Field, Archive, and Material roles or add custom
   Plans.
2. Confirm each role’s source, model, route, modality, cycles, territory,
   generation permission, and budget.
3. Start the Swarm.
4. Watch queues and role stages in Monitor → Swarm.
5. Pause, stop, redirect, or prepare a fork as needed.
6. Inspect each trajectory and its attention path in History.
7. Use Observatory to see shared-analysis and lineage relationships.

The three roles may share a broad analysis, but their distinct focused steps
and decisions remain separate.

### 17.7 Generate and review

1. Choose Generation → Prompt, Current listening, Memory, or Audio variation.
2. Select an available GERM provider and model.
3. Set duration, seed, and operation-specific parameters.
4. Submit the bounded job.
5. Monitor settlement and cancellation state.
6. Inspect the new sound and its lineage in the Library.
7. If desired, listen to the generated output as a new subject.
8. Keep the generated review separate from claims about the parent.

### 17.8 Restart or change workspace

1. Open Workspaces.
2. Select Manual or another operator-created context.
3. Use Open & restart.
4. Wait for the new generation to be published and the page to reload.
5. Confirm the workspace identity in the runtime status.
6. Use Restart Station whenever the current context needs a clean supervised
   process generation.

Old browser tabs cannot mutate the new generation.

## 18. Methodological rules for agents

An agent using the Station should follow these rules:

1. **Inspect the runtime catalog first.** Treat owner capabilities as the source
   of truth for availability, not a remembered model list.
2. **Freeze the source.** Record the source hash, interval, channel/rate view,
   and actual duration.
3. **Separate evidence lanes.** Never merge DSP, model, transcript, memory,
   human, and generated evidence into one undifferentiated answer.
4. **Name the method.** State route, modality, model/deployment, specialist,
   and context policy.
5. **Keep passes independent when independence is the question.** An informed
   pass is useful but cannot be reported as independent corroboration.
6. **Do not infer agreement from repetition.** Similar prose, shared source,
   model family, or shared cache is not agreement.
7. **Preserve absences.** Withheld, unavailable, refused, expired, unretained,
   and undetermined are meaningful states.
8. **Do not turn a model output into a measurement.** Use measured only for a
   declared measurement path.
9. **Do not turn a generated sound into source evidence.** A descendant can be
   reviewed, but it cannot confirm its parent.
10. **Respect source territory and permissions.** Modulation and reasoning
    cannot widen consent, retention, or action authority.
11. **Do not retry ambiguous remote work automatically.** Inspect the ledger and
    owner receipt first.
12. **Treat limits as part of the result.** A ten-second excerpt cannot support
    an archive-scale claim, and a digital DSP result does not prove physical
    capture bandwidth.

## 19. Qualification boundaries

The packaged source catalog records named implementations and regression tests.
All entries are inspectable and unqualified for this source snapshot. Historical
private acceptance records are not transferred. Package and fixture checks do
not establish current model access, media custody, semantic quality or perception.

## 20. First authorized cloud trial

The system is intentionally ready for keys without being ready to spend by
default. The operator must provide:

- Google AI Studio credentials for Gemini, and/or Alibaba Model Studio
  credentials for Qwen Omni;
- Alibaba’s exact regional base URL when that route requires it;
- a rights-cleared, non-sensitive excerpt no longer than the permitted window;
- explicit approval to enable external audio;
- explicit approval to enable the five-dollar total trial ceiling.

The safe order is:

1. enter credentials through the Oída-owned local credential path;
2. verify that saving a key did not enable spending;
3. choose the exact provider/model/deployment;
4. set the global ceiling and optional provider/call caps;
5. enable external audio for the selected source only;
6. run the guarded audio probe;
7. inspect the reservation and terminal receipt;
8. run a small independent comparison;
9. disable the trial after testing;
10. reconcile unresolved holds against the provider’s billing record.

The first practical sequence is one local MOSS or DSP account followed by one
independent Gemini Flash-Lite pass and one independent Qwen Omni Flash pass.
An informed synthesis can be added only after those accounts are retained.

No cloud result should be described as qualified until the exact provider,
endpoint, model ID, credential state, input transport, returned usage, and
source representation have passed the real trial.

## 21. Before an agent works with Khipu

An agent working with Khipu should begin with:

1. Read this document and then the current [contracts](contracts.md),
   [owner integration](owner-integration.md) and [workspaces](workspaces.md).
2. Inspect the active runtime at runtime.json and the owner capabilities route.
3. Confirm workspace ID, generation, owner identity, and storage roots without
   exposing private paths in a user-facing report.
4. Read Oída’s current listening options before choosing a model.
5. Decide whether the task needs measurement, interpretation, memory, generation,
   or a combination.
6. Select the smallest bounded source interval that can answer the question.
7. Keep cloud and external-audio gates closed unless the operator has explicitly
   authorized the trial.
8. Write down the requested and actual model/deployment identity.
9. Inspect the evidence lanes and honest absences before producing a synthesis.
10. Save or export only through the owner contracts; never create a parallel
    record format in the Station.
11. Use History for complete receipts and Observatory only for bounded visual
    interpretation.
12. Stop or restart through the Workspaces controls or supervised launcher, not
    by killing an arbitrary process.

## 22. Source map

The following documents contain the detailed contracts behind this synthesis:

- [Station contracts](contracts.md)
- [Local owner integration](owner-integration.md)
- [Workspace lifecycle](workspaces.md)
- [Station design](design.md)
- [Listening workflows](listening-workflows.md)
- Oída architecture in the Oída repository
- Oída gateway contract in the Oída repository
- Cosmoaudition system contract in the Cosmoaudition repository

## Closing synthesis

Khipu is best understood as an **operational listening
ecosystem** rather than a single audio-analysis screen. Its value comes from
the relationship between bounded sources, declared apertures, differentiated
listeners, accountable memory, situated attention, controlled modulation,
generation, and inspectable lineage.

It can listen to a signal, listen to the same signal again through another
method, let an observation change the next method, search memory for a related
sound, generate a response, and listen to that response as a new object. It can
let three agents follow different paths while sharing a computation honestly.
It can preserve silence, refusal, missing data, uncertainty, and disagreement
as part of the result.

That is the practical meaning of agentic listening here: agents do not merely
write more descriptions. They operate a bounded apparatus, carry forward the
conditions of their hearing, choose what to do next, and leave a trace that
another person or agent can inspect, challenge, replay, or extend.
