# Train V1

Train lives at `/train` on `training-system`, beside Eval. It coordinates private
exploration and future-data preparation under `khipu/train-*/v1` contracts. The
existing `telar/` and `centaur/` identifiers remain readable unchanged.

The implemented local subset includes a metadata corpus view, source/family
restrictions, deterministic reference sessions in English/Spanish, dialog, typed
ideas and human revisions, frozen cycle recipes, procedural PCM16 transforms,
transition records, four-dimensional human reviews and private export previews.
Every start is explicit. A promoted idea does not start a cycle. The current
implementation performs no neural inference and mutates no owner store.

hmm-0 is the proposed untrained Qwen configuration, not a hearing model. It stays
unavailable: the local gateway admits only planning, routing and inquiry, and a Train
dialog task family has not been admitted. L1 produces a procedural transform and is not
reported as a complete listening cycle.

Since P9 (21 October 2026) one neural child route exists: **L3 relistening** with the
`moss-instruct` role. It is available only while Khipu's configured Oída answers with the
`mac-mps` profile and MOSS-Audio-4B-Instruct, and memory headroom meets
`KHIPU_TRAIN_MIN_MEMORY_BYTES` (`[train] min_memory_bytes`; not needed once the model is
loaded). The attempt writes a `khipu/train-cycle-dispatch/v1` record with the live model
identity before calling Oída's `/listen-event` with `privacy_mode: incognito` and
`raw_audio_policy: not_stored`; Oída reads the retained file in place on the encrypted
volume. The returned account is stored only on the volume as a `model_generated`,
`interpreted`, unreviewed tie (`GET /api/owner/train/accounts/{tie}.json`), linked to the
previous listening of the same source as new evidence, not a replay. The call runs under
Khipu's shared listening slot. Oída offers no cancellation on this route, so a cancel after
dispatch discards the answer and counts the call; a timeout or a restart after dispatch is
`unknown` (counted, never re-sent), and holds further L3 starts for five minutes past the
attempt's deadline. Qualified with a live, isolated Oída and MOSS: four listenings left
nothing derived in Oída's home, temporary directory or log. L2, L4 and L5 and the
MOSS Thinking role remain unavailable; five complete recipes are not reached.

## Storage configuration

Train payloads require the selected encrypted APFS sparsebundle on the SD card.
No missing mount is recreated as an internal directory. Unlock/provisioning is
performed by the operator using macOS/Keychain; passphrases never enter project
configuration or logs. The image has not been provisioned by this implementation.
Choose its capacity against current card headroom; the old 90 GB proposal is not
an allocation or a current safe size.

The supervisor forwards `[train]` settings only to Khipu:

```toml
[train]
data_root = "/Volumes/khipu-train/train"
image = "/path/to/khipu-train.sparsebundle"
volume_uuid = "REPLACE_WITH_VERIFIED_APFS_VOLUME_UUID"
# Set these numerical byte floors from a reviewed operation/resource card.
# min_free_bytes = ...
# min_backing_free_bytes = ...
# min_owner_free_bytes = ...
```

The corresponding environment names are `KHIPU_TRAIN_ROOT`,
`KHIPU_TRAIN_IMAGE`, `KHIPU_TRAIN_VOLUME_UUID`, `KHIPU_TRAIN_MIN_FREE_BYTES`,
`KHIPU_TRAIN_MIN_BACKING_FREE_BYTES`, `KHIPU_TRAIN_MIN_OWNER_FREE_BYTES`.
A directory name is insufficient: each access checks `diskutil`'s mounted APFS
UUID, the attached image's encryption and device/mount binding in `hdiutil info`,
a mount parent Khipu cannot write and all three free-space floors. Missing or
incorrect evidence refuses access. [CUSTODY.md](CUSTODY.md) is the operator's
provisioning procedure; `scripts/train_volume.py` reads an attached volume's identity
and prints the settings. Custody was exercised on a temporary encrypted test volume on
21 October 2026; the selected card's provisioning remains an operator task.

Private records and objects are content-hashed, append-only and stored under
`train/workspaces/<opaque-workspace-id>/`. One cross-process writer commits
records/objects on the mounted filesystem, flushes data, then updates an internal
minimal SQLite index with opaque IDs, kind and timestamp only. Reads create
nothing. An explicit rebuild recovers index entries from checked encrypted records;
corrupt private records refuse access. There is no automatic destructive cleanup.

## Source and lineage rules

Corpus starts with Khipu's existing read-only, owner-filtered receipt projection.
Counts are bounded retained-receipt counts, not a full inventory of owner audio.
Audio bytes and independent-family counts may be unknown. Metadata fields do not
contain source captions, transcripts or private paths. Historical activity remains
exploratory, never a controlled Eval trial.

A human declaration binds a receipt key, family, split, exact private audio view
when present, permission basis, allowed exploration/copy scope and expiry. A
retention record alone does not supply a new copy grant. Declare research-sample,
radio and Jev-influenced content restricted. Unknown provenance and rights do not
become training permissions. All parents must share source-family/split lineage;
frozen lineage cannot be reassigned. Reserved families block descendants, reads,
starts, playback and previews. Rights, expiry and current owner visibility are
checked on every dependent read/action. Every future-use status remains
unassessed or awaiting a scoped grant; nothing is marked trainable.

Intake uses collection-relative paths beneath the mounted `intake/` directory,
rejects escapes/symlinks, binds exact bytes, probes PCM16 headers and records a
family/reserved-share report. Originals stay read-only. The technical intake
subset accepts mono/stereo PCM16 WAV, 8–96 kHz, at most 30 seconds and 16 MiB.
Other formats, perceptual duplicate detection, clipping/silence intake metrics,
a complete protected-slice intake workflow and richer owner audio retrieval
remain explicit follow-up work. A future collection needs at least 15% independent
families reserved; no training release can be made by V1.

## Sessions, cycles and review

`local_structured` is an attributed deterministic metadata reference. Its responses
make no acoustic inference or machine-quality claim. Session budgets bound turns,
wall time and dialog text bytes; they do not account for every JSON/index/storage
write. Full admission-time resource accounting remains a live-route prerequisite.
Start/turn/resume keys are idempotent. Resume preserves counters
and deadlines. Restart requires an explicit resume. Sessions never enter the agenda.

The procedural renderer is pinned as `train-pcm16-onepole-am/v1`. It applies an
identity transform, a one-pole lowpass below Nyquist, or sinusoidal amplitude
modulation to a 2–10 second prefix of an approved retained input. Receipts bind
recipe, exact input/output bytes, DSP measurements and partial/full-cycle status.
No perceptual judgment is inferred. Since P9 (21 October 2026) a start records a
`khipu/train-cycle-attempt/v1` and returns at once; the render runs in a child process
(`khipu.train.render_worker`, the same pinned renderer, byte-identical output) so it cannot
starve Khipu. One attempt runs per workspace. Cancellation (`POST
/api/owner/train/attempts/{id}/cancel`) stops the render at its next check and is kept as a
`khipu/train-cycle-cancel/v1` record; the time allowance and a transport stop end it the same
way. Every exit leaves a receipt that names the attempt: `completed` with its tie, or
`cancelled`/`failed` with no outcome. An attempt that loses its process or volume before a
terminal record shows as `interrupted`; nothing restarts it. `POST .../reconcile` records
what is known (a tie already committed, a requested cancel, or an interruption with nothing
replayed), and only then can the recipe be started again, as a new attempt linked to the
unfinished one. Qualified in a running Khipu on an encrypted test volume, including
`kill -9` and volume removal mid-render. Neural recipe execution is not implemented.
Unsupported recipes leave `not_executed` receipts with absent outcomes.

Reviews preserve technical correctness, evidential grounding, conceptual fidelity
and artistic usefulness separately, with eight operations from the master
architecture. Comparison operations require compatible distinct items. Correction
requires a replacement. Prospective review is refused after prior/unknown outcome
exposure. The current UI shows outcomes and records retrospective reviews; randomized
blind review, agreed external reviewer terms and human rubric calibration remain
pending. Keeping an idea does not establish a factual target.

G-caption/O-task/H-decision previews contain an allowlisted reference projection,
review bindings, family lineage and explicit unresolved target/grant gaps. They
exclude unreviewed, reserved, expired, revoked and restricted items; G excludes
model-generated source targets. They are not task-complete training datasets or
releases, and no trainer consumes them.

Research consulted for an idea, tie, session or review is recorded as
`khipu/train-research-exposure/v1` (`POST /api/owner/train/research-exposures`): the exact
references as Oída's `oida/research-reference/v1` names them (`sfref:` digest or local passage
id, title, content digest), with `use: consultation` and `training_permission: not_granted`
fixed by the contract. Previews exclude every item whose own record or any ancestor carries
such a record and say how many were excluded for that reason. A Sonic Field page or a granted
local passage informs a reading; it never grants training use, which needs its own scoped
grant per source. Nothing records exposure automatically yet: no Train route calls Oída. Export contents and eligibility must be
reviewed again when a later task-specific release is authorized.

## Interfaces and verification

Every `/api/owner/train` mutation independently checks local/trusted ingress,
matching Origin, workspace/generation and bounded JSON/idempotency key. The route
registry classifies each action explicitly. Procedural starts use existing transport
admission; no route launches arbitrary tools, downloads, provider fallback or schedules.
Train audio uses Khipu's existing playback-session middleware and never autoplays.

Schemas and canonical generated examples live in `schemas/` and `examples/`.
Regenerate with `python scripts/generate_train_contracts.py`; use `--check` for
verification. Examples are synthetic software fixtures, not corpus/review evidence.
`tests/test_train.py` covers the private boundary and failure/recovery behavior.

This is an implementation candidate. Physical encrypted storage, qualified neural
sessions, five complete user-started listening recipes, blind review/calibration
and richer task-specific previews are incomplete. The source plan's MS1–MS4
acceptance gates remain open; code/fixture checks alone do not close them.
