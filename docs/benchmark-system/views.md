# Eval, view by view

Eval (`/eval`; `/benchmark` redirects there with its query) shares the open workspace. Browsing,
previewing, preparing audio or importing an archive never starts inference. The backend keeps
the `/api/owner/benchmark` namespace and the workspace's `benchmark/` storage paths. The
[operator guide](operator-guide.md) walks the workflow; this page says what each view holds and
which contract it keeps.

**What Eval can run today.** The one executable subject is `khipu-conformance-v1`, a fixed
synthetic subject, not an audio model. It exercises the four installed recipes and the Native,
Guided, Instrumented and Direct Raw request paths, and its constant answer says that no acoustic
judgment occurred. Every record it makes is `fixture`, `quality_eligible: false`, with no model
call and no spending. Live execution through Oída is refused: Oída's routes do not yet establish
exact delivery, input and deployment attestation, subject isolation, a fresh context and
recovery of an unclear outcome. `GET /api/owner/benchmark/qualification` reports these gates,
and a live deployment cannot be frozen or started.

## Overview, Activity and Data: retained evidence

Overview and Activity read Khipu's retained receipt tables read-only (`mode=ro`, `query_only`),
in keyset pages, and report what the data cannot establish. Each read checks the record's current
visibility and routing disclosure; a receipt whose proof is unavailable is left out of details,
filters and aggregates, and its linked parents inherit the restriction. A derived index
(`benchmark/index.sqlite3`) is made only by an explicit rebuild; it holds opaque keys, locators
and hashes, never listening content, and is never the authority for access.

| Method | Route | What it does |
| --- | --- | --- |
| GET | `/api/owner/benchmark/status` | Workspace, storage and index state; creates nothing |
| GET | `/api/owner/benchmark/coverage` | A fresh scan and its disclosure coverage |
| GET | `/api/owner/benchmark/activity` | A filtered cohort, a page, its choices and aggregates |
| GET | `/api/owner/benchmark/activity/{key}` | One receipt's current detail |
| POST | `/api/owner/benchmark/index/rebuild` | An explicit index job (202) |

Data also holds private packages: exports of up to four settled campaigns or four frozen
comparisons with their whole dependency closure, previewed and then saved against the same
digest; imports of those packages and of `khipu/auditumswe-import/v1` envelopes (AuditumSWE 0.1
schemas; YAML is kept as an attachment and never interpreted); replay, which checks every
envelope and hash and recomputes the statistics; and **Check release readiness**, a private
report on one package. An imported campaign can be read and compared, never started, resumed,
edited or judged as a local run. Packages live under the workspace's `benchmark/packages/`.

## Exercises

Four exercises with frozen recipes (`resources/recipes.json`, version 1.0.0): Soundscape to
Text, Sound Matter, Acousmatic Contract and Fart. A recipe holds the exact base prompt and its
hash, the adapted Guided instructions, the eligible conditions, the answer's shape and the input
bounds; `provenance.json` keeps AuditumSWE's Apache-2.0 and AKOÚŌ's MIT notices and their
sources. The installed suite, `khipu-conformance@1.0.0`, has four items and six generated pulse
signals under CC0: they are not recordings, and there is no semantic gold. See
[exercises](exercises.md).

## Runs: campaigns

A campaign is previewed, frozen and started in three separate actions. The plan accepts only
the installed suite, chosen exercises, conditions, a seeded order, one to three attempts, a
5 to 60 second timeout per pass and up to two robustness repetitions on a named subset; the
matrix is capped at 96 trials. Freezing binds the workspace and its generation, every resource
hash, the exact first-pass requests, the order and the retry policy, and runs nothing. Starting
refuses changed resources, a changed generation or changed qualification, and never runs a
settled campaign again; a retry is another attempt of the same trial, not another sample.
The synthetic subject runs under macOS `sandbox-exec`, after a probe shows that private reads,
writes and the network are denied. Runs shows trials, pause, resume, stop and reconciliation;
campaigns use Khipu's transport and its holds.

## Review and Compare

Review prepares a blind task from a sealed response, its reference and the rubric; previewing
creates nothing. A reviewer records criteria, up to five unsupported-claim penalties with exact
quotes, and up to forty claim alignments, each with its support and the reference assertions it
rests on. Audition plays the exact input bound to the task under a neutral file name, through the
playback gate. Edited reviews stay in the tab's memory for 30 minutes and are never stored or
sent as partial reviews. Disagreements are adjudicated additively.

Compare freezes two settled campaigns on one primary condition, with the evaluations and reviews
named explicitly, a seed and the coverage. It is an exploratory comparison within a condition,
not an ablation or a leaderboard: every comparison of fixtures says `quality_eligible: false`,
gives its reasons and has `rank: null`. Missing criteria stay null and are never renormalised.

## Datasets and Studies

Datasets accepts PCM16 WAV originals (8 to 192 kHz, up to 8 MiB and 120 seconds), keeps them
byte for byte under their SHA-256, crops on exact frames and freezes revisions of up to 16
items. Rights and labels are the uploader's declarations. A retained Khipu response can be
associated with a dataset item for a retrospective review, which stays `observational`.
`khipu/eval-dataset-package/v1` carries a revision, its audio and its evidence.

Studies compares two to four arms over a frozen dataset: by **model** (the process fixed), by
**process** (the deployment fixed) or as a **system** (both vary). The matrix is previewed and
frozen; arms run in order under one campaign lease. `khipu/dataset-study/v1` binds the revision,
the arms and their campaigns; one frozen study has one run, and a new run is a new study.
`khipu/eval-study-package/v1` carries a study for replay. The exact owner contract a live arm
would need, `khipu/eval-owner/v1`, is defined and tested against a fake peer only; it is not
wired to a live route.

## Manage

Capacity read from metadata (counts, logical bytes, fixed limits; 80 % is marked near the limit),
provisioning a reviewed archive into this workspace, and removal of local archive copies only.
Paged selectors check at most 20 locators a page. Limits: 2,000 artifacts per evaluator
collection, 256 MiB of audio, 500 campaigns, 100 archive copies or 512 MiB. Nothing is deleted
by age.

## Presets and workspace templates

Each exercise has a versioned preset resolved from the installed, checksum-verified resources,
shared with Quick Setup. Workspaces offers an Eval template: an exact preview of the proposed
workspace and preset, and a separate creation that checks that preview again.

## Not established

No real model has been run through Eval, no real corpus is installed, and no human calibration
or reviewer reliability has been measured. Generated fixtures prove the software's coordination
and nothing about listening. A real pilot is prepared privately: see
[pilot preparation](pilot-preparation.md).
