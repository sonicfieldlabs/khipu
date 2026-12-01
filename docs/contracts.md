# Khipu contracts and boundaries

**Designed, not yet built (30 November 2026):** [Khipu - Centaur Listening System](listening-system.md),
with its contracts for [pools](contracts/pools/README.md), [sessions](contracts/listening-sessions/README.md),
[the line](contracts/line/README.md), [recursion and deciders](contracts/decisions/README.md),
[what agents may reach](contracts/agent-access/README.md) and [the relay](contracts/relay/README.md).
Until they are built, the sections below describe what runs.

## Workspace and owner binding

`centaur/workspace/v1` is the private manifest for one isolated context. Runtime
responses expose only ID, slug, display name, kind and generation; paths remain
operator-local. `centaur/workspace-state/v1` distinguishes the last verified active
generation from a pending restart. In standalone mode Browser Open writes pending
state only; in a supervised stack it records pending state and requests a detached
supervisor switch to manage process generation and writer leases.

Writable owners expose side-effect-free `GET /owner/identity` using
`centaur/owner-identity/v1`. It reports owner, workspace ID, process generation and
an opaque fingerprint of effective owner roots. In workspace mode, mutations carry
`X-Khipu-Workspace`, `X-Khipu-Generation` and the owner binding token. Khipu
independently rejects a browser mutation whose ID or generation is stale. Legacy
owner processes identify their mode explicitly without claiming workspace isolation.

Khipu supplies `GET /api/owner/workspaces`, `/current`, and same-origin create,
rename, archive/unarchive and open routes. Archive refuses active, pending and
write-leased contexts. Read-only summaries are bounded and expose state labels rather
than private paths. See [workspaces](workspaces.md) for switching, adoption and
recovery semantics.

## Local owner coordination

Private owner routes are opt-in and restricted to the configured local owner
origins. `GET /api/owner/capabilities` lists the configured owner names; panels gate
on those names. Every owner action has its own fixed route; there is no generic
operation proxy. Public-only mode rejects owner configuration and private navigation.
Oída owns listening/model execution and situated policy; Akousmata owns canonical
memory and exports; GERM owns generation jobs, audio and lineage. Khipu stores
coordination receipts and reads owner evidence without editing source Auditums.
Unknown actions, redirects, foreign origins and oversized messages are rejected.

Trusted Tailnet ingress is disabled unless the operator supplies exact HTTPS
`*.ts.net` origins. Tailscale Serve may preserve the requesting Tailnet address,
so only loopback or the Tailscale CGNAT/ULA ranges may present those authorities;
mutations also require their exact Origin. Forwarding headers are discarded before
owner routing. Khipu rewrites only parsed redirects back to its own loopback
authority. Credential writes/deletes, budget changes and audio probes remain forbidden
through this ingress.

Khipu has no audio-model inventory of its own. Every selectable deployment and
unavailability reason comes from Oída's listening options. Radio preview uses a separate,
bounded public fetcher; listening resolves a selected directory URL to a configured or
registered Oída source and refuses before capture if none exists. Runtime registration
requires explicit consent, rights and source references and always declares temporary
retention.

Reasoning configuration GET returns `_revision`. Versioned POST compares it under
an application lock, rejects stale settings with 409, and strips the token before
forwarding to Oída. Unversioned owner clients remain compatible. This is a Khipu
write guard, not a distributed transaction with external Oída editors. The browser
serializes shared Reasoning/Re-listening saves and retains unsaved changes while an
earlier request completes.

Listening preflights follow-up modalities and model availability. DSP does not erase
the selected audio model. `GET /api/owner/listening/options` still answers when Oída's
capture sources are unconfigured: `radio_sources` is empty and `capture_error` names the
cause. Run durations accept the generator minimum (0.1 s) up to the model maximum.
`POST /api/owner/control/stop` returns 409 for a run without a live worker instead of
touching another run's stop event. Generation polling distinguishes requested cancellation,
settled execution and receipt availability. Legacy owners without execution metrics
retain their terminal-status compatibility. Completed worker handles are released;
SQLite history remains available after completion.

`/api/owner/history/executions` supports `limit` (1–200), `offset`, `text` and `kind`.
Metadata indexes include runs, attention chains, programs, swarms and standalone
Discovery. Execution detail uses [revision-bound collection pages](history-graph-pages.md)
for runs, discoveries and nested evidence, with a 1 MiB response limit. Open the
selected collection or child execution to inspect retained detail.
This is a merged current index, not a transactionally frozen cross-service snapshot.
Cached snapshots contain at most 200 execution summaries and 30 recent Discovery
receipts; use live pagination for older records.

`/api/owner/monitoring/state` supplies shared summary views. Monitor requests one feed
at two-second active or ten-second idle intervals and stops it when hidden. Complete
run results load through History detail. Timeouts and bounded response parsing prevent
indefinite UI waits; owner jobs continue independently of browser requests. Monitor
orders transport, unresolved work, runs, stages, Swarm, modulation, log, model
activity, explicit probes and capture admission. Diagnostics/capability checks and
capture status are bounded one-shot reads, not evidence that an unavailable owner has
an empty catalog. History owns retained records and execution detail; Observatory owns
a bounded visual projection and fetches record evidence only after selection.

## Eval evidence reader

Eval defines `khipu/benchmark-reference/v1`, `khipu/benchmark-rubric/v1`,
`khipu/benchmark-evaluation/v1`, `khipu/benchmark-review-task/v1`,
`khipu/benchmark-review/v1` and `khipu/benchmark-comparison/v1` for immutable,
hash-bound human evaluation. Null reference coverage is never renormalized; fixture
evidence remains rank-ineligible. See [the operator guide](benchmark-system/operator-guide.md).

Eval defines `khipu/eval-preset/v1` and `khipu/eval-workspace-template/v1`.
`GET /api/owner/benchmark/presets`, `/presets/current`, and `/presets/{id}` share
the exact recipe/configuration/resource resolver. `POST /templates/preview` is
read-only; `POST /templates` verifies its digest before creating an ordinary project
through `WorkspaceRegistry.create`. An optional manifest `eval_preset` stores only
`id` and `sha256`. Existing workspaces need no migration; stale bindings fail closed.
`GET /comparisons/{id}/evidence` revalidates the frozen comparison and returns its
campaigns in configured A/B order and its bound evaluation/review/reference identifiers.
No route changes subject admission or starts work implicitly. See [the operator guide](benchmark-system/operator-guide.md).

Eval defines `khipu/eval-package/v1`, `khipu/eval-archive/v1` and
`khipu/eval-deployment-inspection/v1`. Exports use explicit preview/hash-bound save;
imports preserve exact uploaded UTF-8 bytes, verify the complete dependency closure
and recompute reference/review/evaluation/comparison artifacts using the installed
supported evaluator. They remain non-executable archives under `benchmark/packages`,
separate from native campaign and evaluator stores. Imported checksums do not establish
authenticity of the claimed origin. The private package index stores locators only and
is disposable. Local export downloads recheck current native sources; imports have
explicit local-copy removal and make no remote-erasure claim. Routes and limits are in
[the operator guide](benchmark-system/operator-guide.md). Live deployment inspection performs only fixed
owner GETs and cannot grant campaign admission.

Eval defines `khipu/eval-release-readiness/v1`. Local-owner GETs at
`/api/owner/benchmark/packages/{id}/readiness` and its `/download` subpath revalidate
the package and project source-bound gate states, resource/policy hashes and counts.
They return `Cache-Control: no-store`, contain no response/gold/identity/path payloads,
and never write, inspect an owner, sign or publish. Current fixture-only evidence
cannot become release-qualified. A downloaded report is a private snapshot, not an
approval; see [the operator guide](benchmark-system/operator-guide.md).

The local-owner `/eval` page (`/benchmark` redirects with query preserved) uses `khipu/benchmark-activity/v1` and
`khipu/benchmark-coverage/v1`. `GET /api/owner/benchmark/status`,
`GET /api/owner/benchmark/activity`, `GET /api/owner/benchmark/activity/{key}` and
`GET /api/owner/benchmark/coverage` read existing stores without creating services,
recovering executions or invoking inference. Source coverage states distinguish
missing, unavailable, invalid, limited and withheld evidence. Activity pagination
binds a cohort digest and refuses drift rather than mixing pages from different cohorts.

`POST /api/owner/benchmark/index/rebuild` explicitly builds a workspace-local locator
index and records a durable job status. It stores opaque keys, source row locators and
hashes, not copied listening content. Browsing always checks current sources and owner
disclosure, including linked child receipts; the index cannot grant permission.
All routes require an admitted local/Tailnet peer and same-origin browser access.
Rebuild also uses the existing workspace-generation mutation guard.
The APIs and page are unavailable in public-only mode. See
[the implemented scope and limits](benchmark-system/operator-guide.md).

Eval defines versioned recipes, licensed conformance membership and bounded historical
imports in the same API namespace. Preview is side-effect-free; explicit save binds
the reviewed digest and preserves original artifact bytes/identities transactionally.
References have a separate evaluator projection. Every read rechecks linked owner
disclosure; imported scores never enter ordinary activity/quality aggregates. See
[the operator guide](benchmark-system/operator-guide.md).

Eval defines `khipu/benchmark-plan/v1`, `khipu/benchmark-campaign/v1`,
`khipu/benchmark-trial/v1` and `khipu/benchmark-response/v1` through a strict
server-resolved configuration and append-only campaign journal. Controlled conformance
work participates in transport admission and safe-boundary pause/stop. Unknown outcomes
require reconciliation without redispatch. Only the isolated synthetic executor is
qualified; live deployments cannot freeze/start. See [the operator guide](benchmark-system/operator-guide.md).

## Modulation

Modulation is control-rate at action boundaries: it changes the *options* of the next
admitted step and records what it changed. It never calls a model, captures audio or
edits an Auditum; values are clamped to each destination's declared range and to the
plan's permissions, and a resolved option the run validators refuse falls back per field
with a recorded `skipped` receipt. Permission is never assumed: a plan that does not say
`allow_generation` refuses generation routes, and original-source territory
(`limits.scope == "source"`) refuses `source.ref` routes both at validation and at each
boundary, because a modulated signal would otherwise leave the declared territory. An
option the *owners* cannot honour is refused too — choice routes are checked against the
owner catalogs when the plan is submitted, and a preflight that refuses a resolved option
mid-loop falls back to the step as written, records the refusal on the receipt and admits
the run. A bad modulation never ends a loop. Every admitted step appends one `modulation`
event to the program log before the run starts, so an interrupted loop still shows what
was about to run.

Slew smoothing follows the admission clock: each boundary passes its elapsed seconds to
the resolver, so a route's one-pole filter advances by the real interval between steps
rather than jumping to its target.

The `program.*` destinations decide whether a step is admitted at all. A closed
`program.trigger` gate makes the loop wait: every heartbeat (`clock.heartbeat_seconds`,
default 1 s, minimum 0.25 s) the coordinator re-samples the sources, honours pause and
operator stop through the checkpoint, and consumes the same time window as everything
else — an expiry ends the program. The wait is visible as the program's
`waiting_for` note. `program.stop` with its `hold_samples` set ends the program with
`stopping_reason: "Modulation stop condition · <route>"`; `program.skip_step` records
the step without an owner call; `program.interval_seconds` waits in heartbeat slices
before the admission. A loop that stops by modulation completes with the recorded
reason, the same convention as the stagnation stop.

Discovery plans take `discovery.*` destinations (count, direction, auto-listen); step
plans take the step destinations. `program.*` gates and `modulation.*` parameter routes
are plan-level and apply to both, so an exploration can be gated, delayed, skipped or
stopped exactly like a sequence of listenings. Each cycle samples once and applies the
routes to the exploration's options before it starts, with the same receipt and per-field
fallback.

A source may also drive another source's numeric parameter through
`modulation.<source_id>.<param>` destinations, depth one only: a source that is itself
modulated cannot modulate another, which makes cycles impossible by construction. The
drivable parameters are a fixed whitelist (periods, phase, pulse width, rates,
smoothing, walk step, swing, maximum age, agent cadence and fallback), must currently
be in use on the target, and are quantised to the parameter's declared range. A target
declared after its modulator sees the change in the same sample; one declared before
it sees it on the next. Overrides persist between samples and appear in the receipt.

`GET /api/owner/modulation/catalog` names in `unavailable` any owner whose catalog could
not be read, so an empty option list is distinguishable from an owner that offers nothing.
It returns the destination shapes plus plan-independent
option lists (routes, modalities, available models) and a `choices` block (radios,
cosmic signals, library keys with titles, specialists, generator ranges) assembled from
the same owner catalog reads the preflight uses — data reads, not owner actions.

`POST /api/owner/modulation/preview` is a pure calculation (bounded body 64 KiB,
same-origin, resolution ≤ 512, horizon ≤ 1 h) that samples each source over the horizon
and, with `base_options`, resolves one step's options. `steps_basis` says which clock the
step-counted sources advanced on: a step lasts as long as its listening takes, which only
a run knows, so the preview estimates one from the listening window when base options are
given and advances one step per sample when they are not. `POST /presets/{id}/delete`
removes a saved modulation; the table keeps the most recent 64. Its only outside reading is a
cached Cosmoaudition observation (≥ 10 s cache, kept separately per mode so a fixture
reading is never served to a live source). A reading the owner could not refresh is held
rather than lost, but it is marked stale and says how long it has been held; it is never
reported as a current observation. Staleness is judged against the observation's own
timestamp — ISO-8601, as Cosmoaudition sends it — using the operator's maximum age
tightened by the owner's declared `staleAfterSeconds`; an unreadable timestamp yields no
age rather than a false one. `GET /api/owner/modulation/state` reports live engine snapshots
per active program — samples and the last applied or refused changes; the same slice
appears in `monitoring/state` as `modulation`, which Monitor renders as a table.
Presets live in Khipu's own `modulation_presets` table on this Mac.

`POST /api/owner/modulation/agent/validate` parses a function-agent expression with the
whitelisted interpreter and returns the read names and character count, or the refusal
with its column; it evaluates nothing and touches no owner. Function expressions are
presets (`stagnation ramp`, `budget saver`, `novelty pulse`) or operator text. A Swarm
agent is a `Plan`, so each agent carries its own modulation and engine; agents with
identical plans and seeds replay identically — they differ only through explicit seeds.
Observatory renders each recorded receipt as a `modulation` node attached to the run
whose options it resolved, edge basis `recorded`; a skipped step leaves a node without
a run edge.

Every modulation source is deterministic. A model-backed `agent` kind existed briefly and
was **retired on 2026-09-11**: its whole input was the numeric feedback dictionary and a
static operator brief, so a language model would have mapped a handful of numbers to one
number — losing reproducibility, spending plan budget and requiring a provider, for a
decision an expression makes deterministically and for free. Modulation therefore calls no
model at all, which is what ground rule zero always said. A stored plan naming the retired
kind is refused with a sentence that says to write an expression instead.

Signals and Quick Setup share up to twelve browser upload items (64 MiB each), abort
controllers and Blob URL disposal. Export paginates records in groups of 25 and
retains at most 128 chosen IDs across pages. Exporting does not publish records.

## Approved public reader

The backend reuses `akousmata_app.server.public_router`. Akousmata owns consent,
grants and approved projection; missing store configuration returns unavailable,
not an empty successful archive. Private source audio and owner operations are not
part of the public router. Publication remains a separate operator action.

The bundled reader verifies the manifest's SHA-256 against snapshot and audio bytes.
Its `listeningstackweb/cache-manifest/v1` and `listeningstackweb/snapshot/v1` contracts
represent the declared synthetic stub example. Hash integrity is not a digital
signature or live authorization proof. Manifest, snapshot and audio limits are
16 KiB, 128 KiB and 1 MiB. Expired or corrupt fixtures fail closed. Expiry is checked
on load and periodically; browser throttling may delay checks. Exported copies are
not rewritten by later revocation. Private History receipts are a separate contract,
not additional instances of this narrow public fixture format.

See [owner integration](owner-integration.md), [public delivery](public-delivery.md)
and the Python/browser contract tests for endpoint-specific limits and provenance.

## Acoustics and apertures

Human reference (20 Hz–20 kHz), Beyond (supported disjoint portions outside it), and Centaur are presets over a declaration. Display capture, sampled-representation, analysis and model-input limits separately against the requested bands. Unknown evidence remains `undetermined`; a known exclusion is unsupported and refuses the claim. Digital DSP may omit physical capture and neural-model limits as not applicable with reasons.

Runs accept `aperture` with `akouo/aperture-request/v1` when the owner advertises the
contract; `acoustics.mode` is an available modulation destination. Host resolution
binds source bytes, representation, route, interval and claim kind. Do not reuse
extended-spectrum admission for digital-only claims or let caller/model text resolve
apparatus. Empty Beyond support is unavailable.

Spectral derivatives use `extensions["oida.spectral"]` and native evidence uses `extensions["akouo.agent-native"]`, under explicit 1.8 consumer admission. Object hashes, typed arrays, axes, settings, losses and source/excerpt identity remain inspectable. Projections never replace evidence. Derivatives follow audio retention and forgetting.

Sonified observations retain original units, clock, freshness and transformation receipts; generated audio does not become evidence of acoustic capture. Streaming scope is bounded by the existing registered-source, interval and budget rules; a ring buffer does not grant archive access or wider consent. The operator sees requested and delivered support separately.

## Retention, authority, evidence and readiness

Written from the code on the date of the commit that introduced each item. Where
a contract is declared but not owner-enforced, this says so.

### Retention (`centaur/effective-retention/v1`, `centaur/retention-receipt/v1`)

`RunOptions.retention_mode` takes one of three values.

- `preserve`: the admitted capture is offered to Oída for a managed Library
  copy. Khipu verifies the result by asking for the clip linked to the
  account and names its key; if none is found the receipt says `unverified`.
- `temp_buffer`: a bounded working window with a declared lifetime,
  `max(60, 2 × duration)` seconds unless the operator sets one. The effective
  policy states in words that **no owner enforces this lifetime**; it is an
  intention, not a guarantee. Re-listening refuses once the declared window has
  passed rather than recapturing.
- `do_not_preserve`: no durable copy is requested. Working audio belongs to the
  owner, which does not report its disposal, so the receipt says `unverified`
  rather than claiming a deletion. This is not a RAM-only guarantee.

A source can narrow the choice: a radio source registered `temp_only` refuses
preservation with its reason. A radio opted in to Oída's `research_sample` retention
admits `preserve` as a research sample: Oída keeps the exact listened input, local only,
until its TTL, and the receipt's `location_class` is `research_sample`, never `library`. Varying a sound requires a retained clip, so
`generation: audio` is refused under `temp_buffer` and `do_not_preserve` unless
an existing Library sound is named.

### Action authority (`centaur/action-authority/v1`, `centaur/decision-receipt/v1`)

A decision is context; an admission is authority. Initiator classes are
`operator_manual`, `deterministic_policy`, `model_proposed_admitted` and
`schedule_program_dispatch`. When a reasoning chain stops and the enclosing run
had generation enabled, the generation is recorded as an independent branch
whose authority is the operator's configuration, with the decision attached as
delivered context. When a model proposes an action and the host admits it, the
authority source is the admission: `is_authorizing` stays false on the proposal.

Context linkage is `configured_eligibility`, `delivered_context` or `unlinked`.
There is deliberately no value asserting influence: whether a delivered account
changed an outcome is a comparison, not a receipt.

### Observation and control semantics

A Cosmoaudition sample resolves to one of `applied`, `held`, `skipped`,
`uncertainty` or `refused`. A missing or unusable reading with no previous
output produces a null value and no dispatch, across run options, discovery
options, parameter routes and program gates. Holding the last value is a
declared policy and is marked `held` with the original observation age. A fixed
`uncertainty_output` is emitted only where the operator configured one, and is
never labelled a measurement. An observation timestamped in the future is
`invalid-input`, which its receipt keeps distinct from merely stale.

### Aperture evidence (`centaur/aperture-evidence/v1`)

Four registers, each populated only from receipts: `physical_capture`,
`representation`, `analysis_model`, `perceptual_access`. A register with no
recorded value carries **no number** and reads `unknown`; the response also
lists `unrecorded_registers`. Physical capture is unknown unless a capture owner
records a transducer and calibration. The representation comes from the decoded
features; the model register carries the array the owner recorded, with its
digest, weight manifest and revision basis. A model-free pass reads
`model_free`. Numeric arrays, axes, units and hashes are the evidence; images of
them are views.

### Plan preview (`centaur/plan-preview/v1`)

`POST /api/owner/control/plan/preview` derives the next admitted operation with
no side effect and no inference. It reports the source window, aperture,
effective retention, reasoning and generation settings, the action authority
that would apply, and the traffic kinds the configuration would produce. Model
states are kept apart: `listed` and `available_in_runtime` are answerable from
the owner catalogue; `qualified_for_task` and `used_in_case` are null, because a
preview cannot know either. Budgets belong to the program that will run the
work, so a single-operation preview reports none.

### History and Observatory

`GET /api/owner/history/units` defines the counting units. Swarm, Chain and Loop
detail pages take `child_limit` and `child_offset` and report `child_count` and
`has_more_children`. Counts shown for a Swarm are derived from that Swarm's own
receipts.

Observatory edges carry an `edge_type` and a `traffic_type`. The types are
`source_input`, `derivation`, `reuse`, `account_context`, `operator_config`,
`execution_succession` and `interpretive`. Traffic is `audio` only where sound
itself was supplied: reusing an analysis passes a receipt, so it is `context`.
Interpretive edges, such as two records sharing a saved label, are ours rather
than the record's and are hidden unless the reader asks for them.

### Publication readiness (`centaur/readiness-report/v1`)

`GET /api/owner/observatory/readiness-report/{run}` is read-only and publishes
nothing. It checks retention against the run's own receipt, the four aperture
registers, the absence of private field names in the payload, and the grant
Akousmata holds for the exact record. An unreadable store or an absent grant is
a failed check: no grant is not permission, and a metadata grant is not an audio
grant. Reproducibility uses the four levels of the paper: `inspectable`,
`replayable`, `rerunnable`, `reproducible_result`. A retained and granted media
object is replayable; rerunning needs permitted inputs and a qualified
environment; the contract alone does not establish them.

### Lineage attestation (`centaur/lineage-attestation/v1`)

`src/khipu/lineage_attestation.py`, carried inside
`publication-case/v2`'s trace.

A listening request may declare `declared_lineage`: parent akousma IDs,
typed relations from the Akousma schema vocabulary, and the operation. Khipu
forwards it to Oída, which validates and records it. Unknown relation types are
refused. Declared kinship is merged with owner-observed kinship, never substituted
for it. The generation-review flow declares the generated sound's parent account.

Historical records retain their exact bytes and existing lineage. A separately
bound attestation states a derived join and the receipt used to support it; it
does not rewrite an earlier record or manufacture owner-native lineage.

An attestation is deliberately a weaker object than owner-native lineage, and it
says which it is: `origin` is `deterministic_derived`, `authority` is Khipu,
and `supersedes_owner_record` is `false`. A reader can tell "the owner recorded
this kinship when it wrote the record" from "Khipu noticed afterwards that
its run receipt implied one". Collapsing those would be the same error as calling
a derived edge recorded.

A kinship with only one end is refused rather than half-stated, and a malformed
receipt is reported in `refused` rather than dropped. The module writes to no
store; a test asserts it references no database, filesystem or network call at
all.

### Audio release (`centaur/audio-release/v2`; historical v1)

`src/khipu/audio_release.py`; written by
`scripts/record_audio_release.py`.

`media_included` requires actual verified bytes. An Akousmata metadata grant
is scoped to fields: `publication.grant` uses
`exports.sanitize(record, include_audio=False, ...)`. It cannot authorize audio.

Audio therefore needs its own authorization, naming the asset, exact record ID,
canonical record SHA-256, content SHA-256, audience, authorization revision,
author, timestamp, expiry and basis. **Both are required**: bytes travel only
where the record may be disclosed *and* its audio was separately released.

Two things a release deliberately does not do. It does not decide rights — where
third-party terms apply, `source_terms` names them and the basis names the
operator's attestation, rather than pretending a licence was read by software. And
it does not grant metadata; Akousmata still owns that.

An unreadable release file **raises** rather than reading as "no releases":
failing open would let audio travel that nobody released, and failing closed
silently would hide a corrupt file. A revocation prevents new hosting and export
and says plainly that it cannot retract copies already downloaded.

The `public` projection refuses audio regardless of any release, because public
audio needs an approval this exporter has no way to establish.

The supported writer appends decisions under a non-blocking local lock and atomically
replaces the registry. For each record/asset/audience, the highest revision governs;
a revocation supersedes earlier grants. Duplicate revisions refuse the entire registry.
An expired or future-dated decision cannot authorize bytes. Reauthorization requires
another explicit decision; it never follows from a model or an export invocation.

Historical `centaur/audio-release/v1` entries remain readable but do not authorize
new exports because they lack exact hashes, revision and expiry. None was migrated.
A historical observation cannot authorize a new export under v2. Public audio
remains refused.

### Publication case v2: trace projection (`centaur/publication-case/v2`)

`src/khipu/trace_export.py`, emitted by
`scripts/export_publication_case.py --workspace <root>`.

Version 1 carries owner accounts, claims, assets and limited lineage. Version 2
adds the retained control and program receipts that support the observed
listening, decision, authority, generation and review sequence.

**v2 is additive.** Every v1 section keeps its name, shape and meaning, and a v1
reader is still correct about what it reads. `trace` arrives beside them.

It carries runs (with retention, pass provenance and analysis receipts),
programs, Swarms, one operation per recorded run stage, decisions, authorities,
independent branches, generation jobs and outputs, typed edges, and failures.

Three rules it does not bend:

* **An edge names its receipt.** Every relation carries the field it was read
  from and an origin (`imported`, `deterministic_derived`, `editorial`,
  `constructed`, `unavailable`). Nothing is joined because two things sit near
  each other.
* **Clocks keep their own names.** A run's `created_at`, a step's `at` and a
  record's `created_at` are three clocks and never collapse into one ordering.
* **Absence is a state.** A store that could not be read, a run that failed or
  needs review, a reasoner that stopped — each is exported as what it is. A
  failed run is retained with its stage and error, because omitting it would make
  the case look cleaner than it was.

**Selection states its own basis.** A run is selected when its receipt names one
of the case's records, and each run then declares whether it *produced* a record
or only *mentions* one, with the matching fields named. This matters: a later run
carries earlier record ids inside its `reasoning_chain` as context, so a plain
containment test pulled three runs into a one-record case and made each look
equally like the run for it. Co-occurrence in one receipt is not membership — the
same rule v2 applies to edges. A mentioning-only run contributes its identity and
its relationship, never its operations or its failures.

**The generated-descendant join.** `generation_review` records the generated
sound's parent account and the record that reviewed it. The derived edge is
attributed to Khipu's run receipt. Owner-native lineage is carried only when the
owner supplies it; `trace.not_carried.owner_lineage_edges` records an absence.

The control stores and records use the same `centaur/store-snapshot/v1` set,
with independent start/end intervals. Export refuses when their interval exceeds
60 seconds. This does not make them one transaction. Malformed trace rows refuse
export; unavailable stores and unresolved projected references make completeness
`partial`. These checks do not establish a complete native trace or verify
Station graph synchronization.

### Qualification matrix (`centaur/qualification-matrix/v2`)

`scripts/generate_qualification_matrix.py --output /absolute/private/matrix.json`
observes configured owners into a destination outside the repository. `--check`
compares an existing observation and refuses success when owners are unavailable.
Catalogue membership, provisioning, runtime, qualification, admission and
historical use remain separate. Unknown credentials or availability remain
unknown; no missing field becomes a zero or successful model execution.

### Inventory (`centaur/inventory/v1`)

`scripts/generate_inventory.py` writes `docs/inventory.json`; `--check` fails if
it is stale. The app has no public OpenAPI document. The generator enumerates
registered router trees, descending into included routers and counting distinct
(path, method) pairs for each owner/workspace configuration.

Counts of different kinds are kept in different sections and never summed: an
HTTP route is not a listening route and neither is an argumentative stage in the
paper. Method subtotals add to the total by construction.

Route presets are **not** counted statically, because they are not static:
`listening.py` reads them from `controls["route_presets"]`, negotiated from
Oída. The inventory records a dated observation naming the workspace and
generation that answered, and says plainly that a figure quoted without those
names no subject. AKOUO modes are enumerated from the selected skills resources. Router and
reference-layer resources are distinguished from listening modes. A stored
inventory is a source or observed-owner snapshot, not proof of live availability.

### Capability state (`centaur/capability-state/v1`)

`src/khipu/capability_dimensions.py` is a retained reference/fixture projection.
It is not wired into the live capability catalog or admission. Runtime answers
come from current owner catalogs and the operation policy. Catalogued,
provisioned, resident, qualified, admitted and used were treated as rungs of one
ladder, so a model that was any of them was quietly treated as the others.

They are six independent answers, each carrying the moment it was read:

* Unloading a model does not withdraw a qualification it earned. A qualification
  records a test that happened.
* A cloud model is never locally installed, and is not defective for it.
* Admission answers a *requested action* and can differ by rights and budget; a
  refusal is not an uninstall.
* The owner's qualification word is carried, not translated.
  `local_runtime_detected` is a detection, and flattening it to "qualified"
  would manufacture evidence.
* **Historical use is never inferred.** Only `record_historical_use`, which
  demands an exact deployment id, the operation that used it, and the receipt
  that says so, can fill it in. There is deliberately no variant that accepts a
  model name.

Silence from the owner is `unknown`, which is an answer, not a default of false.

### Disclosure projection (`centaur/disclosure-projection/v1`)

`src/khipu/disclosure_policy.py` binds the allowed field set and audience for
each publication projection.

Akousmata already draws this boundary — its public projection is an allowlist of
*fields*, and its selected export packs are a different, owner-chosen thing — so
the permission is scoped to a field set and an audience rather than held as one
boolean on a record. Three projections:

| Audience | Claim text | Governance | Media |
|---|---|---|---|
| `local` | yes | yes | current owner grant plus exact v2 audio authorization |
| `editorial` | exact-content approval required | exact-content approval required | same two audio gates plus editorial approval |
| `public` | **no** | **no** | **never** |

`public` carries no native claim text: prose may quote a source, name a place or
describe a person, and no metadata grant covers that. It carries no audio either,
because public audio needs its own approval that this exporter has no way to
establish. An editorial grant is not a public licence and does not become one by
being shared.

An unrecognised audience is **refused**, never resolved to the most permissive
projection that still runs. `check_media_permitted` never accepts the grant state
`unavailable`: being unable to ask Akousmata is not permission, and is reported
distinctly from a refusal.

Public output reuses `akousmata_app.publication.public_record`, not native account
or trace builders. The metadata-only `centaur/publication-metadata/v1` envelope
contains approved owner projections under `records`. It contains no native claims,
trace, selection, private extraction totals, denied record identities, lineage,
or authorization history. Refused/stale/revoked records contribute no fields.
This deliberately distinct contract is not a Station publication-case bundle;
This contract alone does not assert Station import support.

### Editorial disclosure (`centaur/editorial-disclosure/v1`)

An editorial audience flag is a request, not evidence of approval. The operator
must provide `--disclosure-decision FILE` containing `state: approved`, audience,
decision ID, positive revision, author, named reviewer, basis, authorization time,
expiry and exact `scope`. Scope binds selected record digests, top-level sections
and a canonical digest of the complete projected content, including nested trace.
Added fields or changed values require a fresh review. The local approval JSON is
an operator attestation, not a signature or an independent rights determination.

`--audience editorial --dry-run --prepare-editorial-decision` prints the full
preview and an **unapproved** decision template. It creates no approval file.
The operator reviews the content, supplies attribution and time limits, and saves
an explicit decision. Approval checks refuse missing, altered, revoked, expired
or mismatched decisions. The exported receipt contains its hash and revision;
personal reviewer/author/basis text remains in the local decision file.

Only exporter-generated extraction times, spread, attempt counters, the WAL
observation and new derived-attestation timestamps may vary between preparation
and execution. Native receipt clocks remain bound. Store digests, watermarks,
producer, selected identities and content remain bound. The export clock and the
fixed disclosure envelope are outside that content digest. Authorization is
rechecked after staging, immediately before promotion. This is a fresh observation,
not a distributed lock against subsequent owner changes or copied approvals.

### Export transaction and file manifest (`centaur/export-files/v1`)

The publication CLI requires a new destination directory beneath an existing,
non-symlink parent. It preflights disclosure and bytes without output writes,
stages in a private sibling directory, copies and verifies media, checks the exact
file set, then re-reads current record/grant/audio/editorial authority before an
atomic no-replace rename. An existing destination, including an empty directory,
is never replaced. Darwin and Linux support this operation; other platforms refuse.

`export-files.json` lists relative paths, SHA-256 and sizes for the case JSON and
unique media files. It excludes itself and is not a signature. The media manifest
retains its typed relative `path`; unrelated native path fields remain scrubbed.
Failure removes this invocation's private staging directory, without touching a
previous release. Interrupted-process debris, if any, is private and never promoted.

`--dry-run` produces a `preview_only: true`, `published: false` wrapper and never
creates output directories or copies audio, even with `--out --include-media
--require-media`. Included flags inside the proposed bundle describe checked
prospective content, not a completed publication. Internal SQLite snapshot files
are temporary and cleaned on exit. `build()` is a pure output preflight; only
`export_transaction()` publishes. Both refusal and successful dry-run paths are tested.

### Media manifest (`centaur/media-manifest/v1`)

`src/khipu/media_packaging.py` sets `media_included` only after locating bytes,
verifying their record digest, copying them into the bundle and checking the
written bytes again. Assets are resolved by content hash, never by an
owner-supplied path.

Four failures stay four states: withheld by permission, permission unknown, bytes
not retained at the owner, and digest mismatch. Each asset carries its own reason.

Packaged files are named by digest, never by any owner-supplied string
because a filename built from workspace text can expose private content or
create an injection surface.

Lookup refuses missing/symlink roots and skips symlink entries. No-follow handles
protect file and directory components. It checks the 512 MiB asset cap before
index hashing and bounds traversal to 20,000 entries, 2 GiB hashed input and 30
seconds. Copies and digest verification are separately byte/time bounded. These
are local filesystem limits, not a hard deadline for a hung kernel/device call.

`reproducibility.asset_scope` lists playable and unplayable asset ids separately.
"At least one replayable asset" is not "this trace is replayable", and a reader
following a case needs to know which sounds they can actually hear.

### Store snapshot (`centaur/store-snapshot/v1`)

`src/khipu/store_snapshot.py` freezes a live owner store before any
exporter reads it. Both exporters previously opened the workspace databases with
`?mode=ro&immutable=1` and the publication exporter advertised that as a safety
feature. It was the opposite of one. `immutable=1` is the *caller* promising
SQLite that the file will not change, which licenses SQLite to skip locking and
change detection; against a store a session is still writing, the promise is
false and the documented consequence is a wrong read. A disposable fixture
reproduced it: a row committed after a checkpoint was returned by an ordinary
read-only connection and not by an immutable one
(`tests/test_store_snapshot.py`, kept red-able on purpose).

The repair is to make the promise true rather than to drop it. Each store is
copied with SQLite's online backup mechanism, which is built to run against a
live writer and restarts itself if the source changes mid-copy; the resulting
file is genuinely frozen, and *that* is what is then read immutably. The source
is never written to, checkpointed or vacuumed — a reader that repairs what it
reads is not a reader — and a bounded retry refuses rather than exporting a
smeared copy.

Each snapshot carries a receipt: the frozen file's digest and size, the instant
it was taken, the attempt count, and a watermark of row counts and maximum
rowids per table. `SnapshotSet` records several stores together and states
plainly that they are **not** atomic across stores: they were frozen at
different instants, `spread_seconds` says how far apart, and
`require_join_window` is enforced when obtaining the export receipt, with a
60-second limit over start/end intervals. Each snapshot has an owner-unique
private path; same-basename stores cannot overwrite each other. The default
15-second total snapshot deadline covers backup progress, retries, validation and
hashing. Interrupted or failed snapshots are removed. Counts/max-rowids remain
diagnostics, not revision identities; snapshot and selected-record digests bind bytes.

`source_wal_observed_at_start` is an observation of one instant, not a property.
SQLite deletes the `-wal` sidecar when the last connection closes cleanly, and
the live Akousmata store was observed both with and without one inside a minute
during this repair — which is exactly why whether a file is safe to read
immutably cannot be decided by looking at it, and why the snapshot is taken
unconditionally.

The extraction receipt is deliberately kept out of the bundle's own identity, so
a second export of identical content need not invent a new semantic release
merely because it was extracted later.

### Publication case (`centaur/publication-case/v1`)

`scripts/export_publication_case.py` selects records from a workspace store
frozen first as a `centaur/store-snapshot/v1` staging copy, by stored content
(`--match`) or explicit identity (`--record`, repeatable, and refused when an
identifier has no record). The bundle's `selection` states which rule was used and the
identifiers it named, so the choice can be contested. It writes one bundle: accounts with the four
aperture limits read from receipts or `unknown`; every claim each AKOÚŌ route
made, keyed by the six versioned claim statuses and kept per route; a governance block
of honest absences, route decisions and actions, which are not claims about the
sound; typed relations only where lineage states them; reproducibility as one
of the four named levels. Every claim and every asset names the `account_id` it
belongs to. Media travels only where Akousmata holds a current
grant, in Akousmata's own vocabulary (`granted`, `unpublished`, `stale`,
`revoked`); an ungranted asset is still named and digested, and being unable to
ask is reported as `unavailable`, never as a refusal. Every absolute path in any
string is reduced to its leaf. A disclosure check over the finished bundle
aborts the write. The bundle records its `producer`: Khipu version, commit,
whether the tree was dirty, and the exporter's contract.

### History export (`centaur/history-export/v1`)

`scripts/export_history.py` writes a workspace's runs, programs and record
metadata under an allowlist: a column not named in the exporter is dropped, so a
later schema arrives absent rather than exposed. The control tables store one
JSON document per row in a `payload` column; the exporter projects that document
onto the same allowlist, reading nested fields (`route_preset`, `listening_mode`,
`source_kind`, `retention_mode`; a program's `role`, `name`, `kind`) from named
paths and nothing else from the document. No audio travels under any grant.
The same producer block and disclosure check apply. This exporter is
**local-only**; an allowlist alone
does not authorize sharing a workspace's identities/history. Malformed payloads
refuse export, and writing uses a private stage and atomic no-replace directory
promotion. A separately approved shared-history workflow remains release work.

### Acquisition receipt (`oida/acquisition-receipt/v1`)

Oída's receipt for one admitted capture, carried in every radio account:
source descriptor with the operator attestation and the station's own terms,
`sampled_format_basis` (probed or declared), consent state, and the capture's
start. It is an owner receipt; Khipu copies it and does not amend it.

### The three exporters

| Script | Emits | For |
|---|---|---|
| `export_observatory.py` | Khipu's own cached HTML reader from host-approved projections | Khipu's `public_only` mode; a reader with no live owners |
| `export_publication_case.py` | v1/v2 case or metadata-only projection, according to audience | locally inspected cases, explicitly approved editorial cases, or owner-approved public metadata |
| `export_history.py` | `centaur/history-export/v1` | local inspection; no sharing permission inferred |

The first is not superseded by the other two: they produce data for another
application, it produces a reader. It is kept for that mode and is not the path
the Station uses.

### Contract index

Every `centaur/` identifier in `src/` and `scripts/`, so a reader can find the
owner of a string they meet in a receipt. A test fails when one is added here
without appearing in the code, or in the code without appearing here.

| Contract | Where | Meaning |
|---|---|---|
| `centaur/action-authority/v1` | `authority.py` | who initiated an action, and that host admission, not a proposal, authorised it |
| `centaur/adoption-inventory/v1`, `centaur/adoption-receipt/v1` | `adoption.py` | legacy records taken into a workspace, and the receipt for each |
| `centaur/agenda-entry/v1`, `centaur/agenda-occurrence/v1` | `scheduling.py` | a pinned configuration and one scheduled dispatch of it |
| `centaur/aperture-evidence/v1` | `acoustics.py` | the four limits, from receipts or `unknown` |
| `centaur/comparison-manifest/v1`, `centaur/comparison-pass/v1` | `situated.py` | a re-listening comparison and one pass within it |
| `centaur/configuration/v1` | `control.py` | a saved run configuration; a recipe, not an execution |
| `centaur/decision-receipt/v1` | `authority.py` | a situated reasoner's typed decision |
| `centaur/effective-retention/v1`, `centaur/retention-receipt/v1` | `retention.py` | the resolved retention mode and what custody Khipu can vouch for |
| `centaur/history-export/v1` | `scripts/export_history.py` | see above |
| `centaur/listening-pass/v1`, `centaur/listening-sequence/v1` | `situated.py` | one pass and the ordered sequence it belongs to |
| `centaur/observatory-export/v1`, `centaur/observatory-projection/v1` | `observatory_export.py`, `observatory.py` | the cached reader bundle and the bounded evidence projection |
| `centaur/owner-identity/v1` | `owner_binding.py` | an owner's workspace binding |
| `centaur/plan-preview/v1` | `control.py` | the effective plan before any work is admitted |
| `centaur/publication-case/v1` | `scripts/export_publication_case.py` | see above |
| `centaur/radio-catalog/v1`, `centaur/radio-check-report/v1`, `centaur/radio-plan/v1` | `source_inputs.py`, `scripts/check_radios.py` | the packaged catalogue (retired on 13 November 2026; Khipu's station list is now projected from `khipu/sources/v3`), a probe report, and a radio listening plan |
| `khipu/sources/v3` | `source_registry.py`, `sources.json` | the source registry Khipu and a radio supervisor both read: each source's terms, read and dated, the uses they allow (analysis, text publication, temporary recording, live listening, window replay), its state and its measured profile |
| `khipu/arrival/v1`, `khipu/arrivals/v1` | `arrivals.py` | audio delivered to a running Khipu and kept at the operator level until it is listened to: the receipt (digest, what was measured, the sheet its sender declared, its listenings) and the list. See [`contracts/arrivals`](contracts/arrivals/README.md) |
| `khipu/listening-queue/v1`, `khipu/listening-queue-item/v1`, `khipu/monitoring-brief/v1` | `listening_queue.py`, `preparation.py`, `monitoring_brief.py`, `transport.py` | prepared listenings held until Khipu is free and dispatched once at most from the transport's tick; where an order entered (`request_origin` on runs and programs); and a brief of what runs and what waits. See [`contracts/listening-queue`](contracts/listening-queue/README.md) |
| `centaur/readiness-report/v1` | `observatory_export.py` | see above |
| `centaur/simulated-benchmark/v1`, `centaur/synthesis-report/v1` | `scripts/benchmark_simulated.py`, `situated.py` | a designed-signal benchmark and a comparison synthesis |
| `centaur/stack-status/v1` | `scripts/stack.py` | the supervisor's process and workspace state |
| `centaur/transport/v1` | `transport.py` | admission, unsettled work and scheduler state |
| `centaur/workspace/v1`, `centaur/workspaces/v1`, `centaur/workspace-state/v1`, `centaur/workspace-runtime/v1`, `centaur/workspace-restart/v1` | `workspace.py` | a workspace manifest, the list, the active generation, runtime facts, and a supervised restart |

### Listening Station contracts

`telar/station-event/v1`, `telar/station-timeline/v1` and `telar/station-sessions/v1`
(`station_projection.py`) turn retained receipts into the content-free typed events
the Listening Station player, Khipu's Station page, reads. `station_feed.py` journals them;
`station_api.py` serves `/api/station/v1` under Khipu's own peer rule (hello, snapshot,
feed, content, sessions, timelines, audio, peaks) and the Station section's owner routes
(`/api/owner/station/settings`, `/status`, `/preview`, `/journal/reset`, `/sessions`,
`/packages`, `/packages/{name}/{file}`); pairing was retired on 25 September 2026; `station_package.py` writes `telar/station-package/v1` offline packages; `station_settings.py` holds `telar/station-settings/v1`. Implemented in source
and unit-tested, not runtime-qualified. Separate runtime evidence is required.

### Qualification and runtime identities

- `centaur/qualification-matrix/v2` (`scripts/generate_qualification_matrix.py`)
  writes a separate explicit private output. Availability is an owner
  advertisement, not a successful run. Unobserved routes are null, unavailable
  cloud causes remain undetermined, and an unobserved owner returns exit 2
  without overwriting the last observation. V1 remains frozen historical evidence.
- `centaur/claim-source-verification/v3` (`scripts/refresh_register_commit.py`)
  binds the frozen register digest and current source, scripts, tests and build
  manifests to a no-skip execution of its named tests and semantic checks. It
  includes dirty and untracked files; a changed or deleted file invalidates it.
  It does not renew historical runtime qualification.
- `centaur/runtime-identity/v1` (`runtime_identity.py`, `/runtime.json`) exposes
  a Python-source digest captured when the app is constructed, source version,
  Python version and installed distribution versions. No absolute paths,
  credentials or environment values are included. It does not hash dependency
  contents, static assets or in-memory code, and is not a health/qualification
  verdict. Existing processes must be restarted onto a reviewed candidate
  before they can expose this field.

### Capture-source admission

Radio stations become listenable through Oída's own manifest, generated by
`scripts/generate_capture_manifest.py` into the workspace and loaded through
`OIDA_CAPTURE_SOURCES`. Each entry carries the operator attestation and that
station's own terms. A station the probe cannot reach is written with
`consent: unknown` and appears as a candidate. Oída couples the `public_radio`
network policy, which routes the stream through its guarded fetcher, with
`temp_only` retention, so a durable library copy of radio is not available through a
manifest. The one exception is `--research-sample <id>` with the operator's
`--research-attestation-file`: that station becomes `research_sample`, and Oída keeps
the exact input of a listening that preserves it, local only, deleted after the TTL
(`--research-ttl-seconds`, at most 30 days). See Oída's `docs/source-admission.md`.

### Listening identity

Oída owns `LISTENING.md` and stores it in the active workspace, so every
workspace keeps its own revision and the digest travels with the passes that
used it. Khipu edits it through Oída's route and never writes the file.
When Oída is unavailable Khipu shows the workspace copy read-only and
refuses edits. Khipu ships a default identity, offered as a starting
revision.

## Current maintenance boundaries

See [maintained boundaries](architecture-maintenance.md) for pure request/plan
contracts, owner settlement adapters, frontend state ownership and retained
compatibility fixtures, and [local manual testing](local-manual-testing.md) for the checks a
person runs.

## Train V1 preparation

`/api/owner/train/status`, `/api/owner/train/corpus` and
`/api/owner/train/records` provide local Train status and permitted evidence.
`/api/owner/train/sources`, `/api/owner/train/families`,
`/api/owner/train/intake`, `/api/owner/train/sessions`,
`/api/owner/train/ideas`, `/api/owner/train/recipes`,
`/api/owner/train/reviews` and `/api/owner/train/previews` require explicit
same-origin, workspace-bound, idempotent mutations.

Implemented records: `khipu/train-source/v1`, `khipu/train-family-registry/v1`,
`khipu/train-agent-config/v1`, `khipu/train-session/v1`, `khipu/train-idea/v1`,
`khipu/train-cycle-recipe/v1`, `khipu/train-cycle-receipt/v1`,
`khipu/train-tie/v1`, `khipu/train-review/v1`, `khipu/train-export-preview/v1`.
Each has a generated schema and canonical **synthetic** example under
[`docs/train/`](train/README.md). They establish byte/structure contracts, not
rights, scientific eligibility, neural route qualification or training permission.

Dataset-release, trainer-job and model-release contracts are reserved for later
versions and are not implemented. Train V1's current subset and incomplete gates
are documented in [Train V1](train/README.md).
