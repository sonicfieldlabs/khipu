# Private pilot preparation

The local preflight checks supplied private corpus and preparation manifests.
It does not dispatch an owner or establish corpus, runtime, calibration or
scientific qualification. Missing evidence remains pending.

## Prepare private custody

Keep the corpus, masters, renditions, rights/consent records, reviewer identities,
sealed labels and approvals outside Git. Generate an empty starter manifest:

```sh
uv run --locked python scripts/check_eval_pilot.py --template --out /private/new-pilot.json
```

Choose an actual private directory in place of `/private`. Output must be new and
outside the Khipu checkout. Files are created with mode 0600. The template contains
null protocol/owner bindings and empty asset, judgment and acceptance lists.

Populate `khipu/private-pilot-preparation/v1` without changing frozen resources.
Every file binding has a relative `path` and the exact lowercase SHA-256 of its
bytes. Paths stay beneath the manifest's custody directory; symlinks, traversal,
missing/changed bytes and files larger than 128 MiB are refused. The manifest is
bounded to 2 MiB. No arbitrary filesystem path is exposed through a web API.

## Required preparation records

| Section | Fields / evidence | Qualification still required |
| --- | --- | --- |
| `protocol` | File binding for frozen cohort, exercises, conditions, apparatus, seeds, exclusions, retries, estimator and budget proposal | Accountable review and preregistration before real dispatch |
| `assets` | Unique `id`, `source_group`, `split` (`development`, `calibration`, `held_out`), exercise, master/rendition bindings, transformation, provenance, rights/consent and reference bindings | Rights/consent, exact excerpt/transform interpretation, meaningful grouping and independent source evidence |
| `owner` | Deployment/revision; workspace, effective configuration and qualification-session bindings; every proof below | Actual owner/runtime behavior and spending authority; declarations and hashes are insufficient |
| `calibration_protocol` | Frozen sample, blindness, training, reviewer overlap, axis-specific analysis, uncertainty, bias and held-out assessment | Actual independent listeners/judges and approved task-specific methods |
| `judgments` | Calibration item ID, private reviewer alias, prediction and receipt binding; absent predictions/receipts are null | Alias inequality does not prove independence; an agreement count does not validate a judge |
| `accountable_acceptances` | Private file bindings for role/approval records tied to exact protocol bytes | Actual authority, signatures/conflicts and approval authenticity |

The first technical probe admits nonempty, uncompressed PCM WAV masters and
renditions only. It checks headers and declared frame payload length without
resampling, listening, inference, semantic labeling or perceptual claims. Other
audio formats require an explicit later adapter. Exact duplicate rendition bytes
are refused for sampling review. Declared source/near-duplicate groups cannot
cross splits; undeclared perceptual similarity is not detected. Acousmatic
matched-set membership and its three roles still need the existing dataset
contract and a reviewed protocol; this preflight alone does not validate them.

Owner proofs use the existing exact-delivery boundary:
`exact_delivery`, `fresh_context`, `no_fallback`, `idempotency`,
`cancel_settlement`, `cost_reservation`, `input_isolation`.
Bind session evidence of exact system/user/audio bytes and transforms, effective
deployment/settings, context/filesystem/network isolation, stop/recovery,
uncertain outcomes, settlement and budget holds. All declared proofs must be
present, but their contents are not authenticated or automatically accepted.
The existing Oída adapter and live study matrix remain closed to real execution.

## Inspect supplied preparation

```sh
uv run --locked python scripts/check_eval_pilot.py --manifest /private/pilot.json --out /private/new-preflight.json
```

This is read-only with respect to corpus/evidence. It writes a new local report
without names, paths, labels or subject responses. The report binds the input
manifest and referenced file hashes, counts corpus/split coverage, and gives
explicit pending or human-review-required gates. It does not dispatch owners,
initialize models, spend, approve rights or record scientific acceptance.

Calibration assignments must name calibration items and unique item/reviewer
pairs. Observed predictions require a receipt. Missing judgments stay null.
The descriptive agreement denominator contains items with exactly two complete
assignments; incomplete items are disclosed. Three-or-more-reviewer designs need
a declared later analysis rather than silently choosing a pair. Output records
agreements, disagreements and raw exact-label agreement only. It does not estimate
chance correction, uncertainty, bias, ordinal/continuous agreement or judge validity.

Even when every file is supplied, `execution_available`, `quality_eligible` and
`publication_enabled` remain false; rank remains null. Hashes establish file
identity, not truth, independence, rights or approval. Live admission requires a
separately implemented versioned owner/corpus verifier and actual qualification.

Real execution requires a versioned corpus and owner verifier, an independently
reviewed protocol, actual calibration evidence and accountable spending admission.
The preflight cannot authorize a campaign or a publication.
