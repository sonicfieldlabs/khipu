# Local Eval operator guide

Eval shares Khipu's active workspace. Browsing, preparing audio, importing an archive and provisioning a dataset do not start inference. Current runnable campaigns and studies use synthetic conformance responses; real owner execution is still gated. Keep generated controls distinct from recordings, actual listening, human calibration and scientific qualification.


## Prepare a small dataset

1. Confirm the active workspace in Khipu's header. Open **Eval → Manage** to inspect capacity, then **Datasets** to prepare inputs.
2. Upload PCM16 WAV originals: mono/stereo, 8–192 kHz, at most 8 MiB and 120 seconds each. Declare the source, rights and rights details accurately. The bulk form accepts up to eight files / 24 MiB total decoded audio (8 MiB each; 33 MiB streamed JSON ceiling including base64 padding and metadata) and applies the same declaration to every file; use separate batches when provenance differs. Preview the full batch, inspect the resulting IDs and metadata, then explicitly save it.
3. Crop an original if necessary. Cropping preserves exact frame boundaries and parent provenance; it does not normalize, mix or resample. Keep originals available for replay. Convert unsupported formats outside Eval and document that transformation before uploading.
4. Add dataset items in the form, or paste a manifest under **Paste dataset membership as JSON**. Preview and freeze the revision. A dataset holds at most 16 items / 48 clips. Later changes create another revision; they do not edit a saved dataset.

| Exercise | Input duration | Membership considerations |
| --- | --- | --- |
| Soundscape-to-Text | 20–30 seconds | One scene input |
| Sound Matter | 2–15 seconds | One material/event input |
| Acousmatic Contract | 2–12 seconds per clip | Complete set with declared `authentic`, `constructed` and `near_foil` roles |
| Fart | 2–20 seconds | Explicit target/foil/undetermined label and label source; include a Sound Matter or Soundscape baseline in a study |

Membership labels and rights are user declarations. They do not establish verified semantic gold. Use `pilot`, `development` or `held_out` deliberately; a held-out label does not prove that a model never encountered the material.

Example membership JSON, replacing the placeholder with an audio ID from this workspace:

```json
{
  "name": "Listening pilot revision 1",
  "description": "Source and selection rationale",
  "items": [{
    "id": "matter-01",
    "exercise": "sound_matter",
    "asset_ids": ["REPLACE_WITH_LOCAL_AUDIO_ID"],
    "roles": [],
    "split": "pilot",
    "label": "undetermined",
    "label_source": ""
  }]
}
```

The selected frozen dataset exposes conformance preset links. These resolve the same recipe used by Quick Setup and workspace presets. Use **Studies** to configure a dataset comparison; use **Runs** to inspect its resulting campaigns and transport state.

## Curate references and adjudicate

Select a frozen dataset in **Datasets**. Use the individual reference form, or **Add references in a reviewed batch → Create reference JSON template**. The template covers up to eight items and uses the exact rubric keys and clip IDs. Fill authors, assertions and sources; remove unsupported assertions rather than inventing them. Up to 32 requests can be previewed/saved together, within the 262 KiB request bound. For larger datasets, prepare several batches.

Each JSON request contains `item_id`, `author`, a stable `idempotency_key` and `assertions`. Each assertion contains `id`, `clip_id`, `criterion`, `text`, `basis` and `source`. Allowed bases are `human_report`, `source_record`, `measurement` and `synthetic_generator`. For example:

```json
[{
  "item_id": "matter-01",
  "author": "Curator identifier",
  "idempotency_key": "pilot-matter-01-curator-a-v1",
  "assertions": [{
    "id": "timbre-01",
    "clip_id": "REPLACE_WITH_LOCAL_AUDIO_ID",
    "criterion": "timbre_sonic_matter",
    "text": "REPLACE_WITH_AN_EVIDENCE_SUPPORTED_OBSERVATION",
    "basis": "human_report",
    "source": "REPLACE_WITH_LISTENING_RECORD_OR_SOURCE"
  }]
}]
```

Do not change an existing idempotency key's content. A correction gets a new key and retains the earlier record. Parent references must already have been saved; a batch cannot create parents and their adjudication together.

Open **Adjudicate independent dataset references**, choose an item, and select independent parent references: at least two, or three for Acousmatic Contract. Inspect each parent's assertions. Copy a parent's assertions into the editable draft only as a starting point, reconcile them, identify a different adjudicating curator, and explain the reconciliation. Preview, then save. Curator independence is checked by the stored declarations; the software cannot authenticate who listened. Reference adjudication is distinct from response-review adjudication and does not certify semantic gold.

Reference pages contain the workspace collection; the adjudication panel displays matching independent references for the selected item from each page. Continue through pages if none match. Sources are rechecked; after disclosure expiry, use **Refresh references**. Hiding the page or changing workspace clears private evidence and active requests. These forms are not a durable unsaved-work queue: retain any source notes you need in your own approved location.

## Execute and compare a study

In **Studies**, select the frozen dataset and exercises, declare the model/process/system axis, and configure two to four arms. Preview the exact matrix and freeze it before running. Only the synthetic conformance subject is currently admitted. Naming an arm after a model does not produce evidence from that model.

Start explicitly, inspect progress in Runs, and use the existing pause/stop/recovery controls. A frozen study has one immutable run binding. To perform another run, freeze a new configuration or seed; do not overwrite an earlier study. A workspace activation change can invalidate an old admission even when the workspace name is unchanged.

Select the retained responses and references, then use **Review** for blind assessment and review adjudication. Return to Studies, select the reviews for comparison, preview and save. Missing criteria remain null; coverage is not silently renormalized. Acousmatic estimates require matched complete sets. Fart's primary score needs a fully reviewed Sound Matter or Soundscape baseline from the same arm. Synthetic responses and generated grades remain ineligible for model-quality ranking.

Export a study comparison from its saved detail. Use **Data** to inspect, recompute, download or import the private package. Study packages contain their dataset archive and checked study/run/comparison artifacts. Package limits favor small pilots: the outer archive is at most 32 MiB, the nested dataset archive retains its 24 MiB decoded bound and 1,000-artifact bound, and base64 nesting adds overhead. Export previews report admission failures before saving.

## Provision an archive into another workspace

Import the dataset or study package through **Data** in the destination workspace. Import is data-only: it does not install runnable datasets, campaigns or owner operations.

In **Manage → Provision audio in this workspace**, select the archive, name the new dataset and explicitly attest permission to copy its audio. Preview the source identity, target workspace, ID mapping, membership and capacity. Then choose **Provision reviewed dataset** and follow the resulting dataset link. This separate action copies exact original/cropped bytes and preserves crop provenance, roles, labels and split; it freezes a local revision and a provenance receipt. Local IDs can differ from archive IDs.

Historical references, reviews and results remain inside the archive. They are not copied into fresh judgments or counted as independent new evidence. Create local references and a new study when appropriate. Owner-linked recordings are rejected by this copy path: provision through their original owner so that permission bindings are preserved. The archive's origin is declared provenance, not proof of authenticity.

Provision previews count new audio metadata, dataset and provenance-receipt slots, plus audio blob capacity and artifact size. Reused identities do not consume new slots. Capacity is checked again before saving and is not a reservation.

If provisioning is interrupted, the response reports rechecked completed IDs, remaining steps, and whether the dataset and receipt exist. Preview and save the same archive/name again. Individual retained artifacts are idempotent; an interrupted operation may leave a prefix of uploads/crops or a dataset without its final receipt. There is no automatic rollback or deletion. Keep the source archive until provisioning succeeds and you have verified the new dataset.

## Capacity, paging and retention

Manage reports current logical bytes, counts, fixed admission limits and incomplete measurements. It reads filesystem metadata, not audio payloads. It does not measure physical/reclaimable disk space or verify source permissions. Headroom is advisory: concurrent writes and detailed validation can still reject an operation. The owner ledger reports file bytes; it does not infer remaining operation slots from SQLite file size.

Audio/dataset selectors, studies/comparison selectors, archive lists and the new reference selector use pages of at most 20 locators. Every selected row revalidates its sources. If the collection changes between pages, use **Refresh** to return to a current first page. Reference adjudication filters by the current dataset and item, reports matching and unavailable discovery counts, and revalidates selected parents across pages. A complete-item template includes every Acousmatic clip for one curator; collect three independent curators before reconciliation. Copied assertions and reconciliation notes clear on deselection, close, source failure or expiry. Successful automatic source checks renew the 30-second disclosure lease every 15 seconds; drafts are not durable independent notes.

An unavailable count means a selected locator could not be validated; it does not mean that evidence was deleted. A selected record can still be opened directly when it is outside the current list page. Some older review/campaign selectors still use bounded legacy scans; the collection is bounded.

Important limits include 2,000 artifacts per evaluator collection, 256 MiB of audio blobs, 500 campaigns, and 100 archive copies / 512 MiB. The report marks 80% usage as near the limit. Original audio, journals and evaluator evidence have no automatic age-based deletion. Use a separate workspace for a new cohort when original-source capacity is reached; cross-workspace provisioning copies data rather than freeing the original workspace.

Archive pages validate only the selected payloads. The disposable index is shown as `missing` or `unchecked` until explicitly rebuilt; it does not cache source permissions. Study evidence exposes partial discovery when rows are unavailable or a bounded scan stops. An unrelated corrupt study binding does not block an intact study; its own damaged/missing binding or conflicting bindings do.

To remove expendable local **archive copies**, select up to 20 in Manage, preview the exact IDs and bytes, then explicitly confirm removal. This removes only those archive files and the disposable archive index. It preserves original audio, campaign journals, evaluations, provisioned datasets and external/downloaded copies. Corrupt archive copies appear as removal-only entries with a validated local locator, byte count and safe reason; their payload is never displayed. A stale preview is rejected. An unexpected filesystem/process interruption can leave a partly removed selection; refresh and inspect before selecting the remaining copies. This is not secure erasure or a source-forgetting workflow.

For audio/reference batches, every input is validated before saving starts. Individual writes are atomic and idempotent, but the batch is not one transaction. A returned `partial` result shows named retained entries and how many remain, with a retry button and expandable detailed receipt. After-write failures re-read the expected artifact before reporting progress. Preserve the same files/declarations or reference keys, preview again and save to resume. If content needs correction, use new identity keys where applicable. Do not assume an HTTP interruption means nothing was written.

## What remains before real benchmarking

The local software workflow can be rehearsed now. Real model execution still needs a separately implemented and qualified owner transport with exact delivery, fresh context, deployment attestation, idempotency, cancellation settlement and spending admission. That work is not enabled by an imported package or an advertised capability.

When recordings arrive, verify rights, prepare a small balanced pilot, check exact membership and audition, curate independent references and perform real human review/calibration. Rehearse export/import/replay before expanding the corpus. Physical audio behavior, model quality, reviewer reliability and scientific release qualification require their own evidence; generated software fixtures do not close those gates.

## Contracts and provenance

Use the exact deployment, delivered prompt, input digest, context condition and
call-count receipts when evaluating an owner. General model execution remains
gated until the owner can prove the requested condition. Ordinary enriched
listening is not automatically a controlled prompt-only experiment.

Retrospective cohorts retain missing-source, withheld and billing coverage states.
Imported evidence preserves its original identity and version; importing does not
qualify a deployment. See [provenance](provenance.md) for adaptation boundaries.
