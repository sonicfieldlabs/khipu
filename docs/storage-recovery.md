# Storage reports and recovery

Eval audio publication now writes an immutable `khipu/audio-publication/v1` intent before publishing WAV bytes. The content-addressed WAV is staged, fsynced, atomically renamed, and its directory fsynced independently of metadata publication. Metadata is then published using the existing immutable, idempotent artifact writer. Upload and crop publication serialize through the publication lock; the blob lock still serializes quota checks. In-memory batch/provision previews remain entirely in memory.

A failure before WAV publication leaves `bytes_pending`, recoverable by the same upload/crop retry. A failure after WAV publication leaves `metadata_pending`; verified intent and bytes can reconstruct the missing metadata. Completed intents remain provenance. Existing pre-intent files remain supported. Unknown orphan bytes cannot be assigned invented provenance and are retained for explicit review or an identical source-qualified re-upload.

## Eval maintenance API

`GET /api/owner/benchmark/storage` is a report. It lists publication state, blob reachability, unverified metadata counts, audio usage, and policy. It does not hash every WAV or delete anything. It applies current source access checks before returning bound metadata. Corrupt/unverified metadata makes reachability uncertain, never a cleanup authorization.

To repair selected metadata, POST `{"publication_ids":["..."]}` to `/api/owner/benchmark/storage/repair-preview`. Review the exact plan and then POST the same selection with `"expected":"<preview sha256>"` to `/storage/repair`. The final operation revalidates workspace binding, intent hashes, current source access, WAV identity/format, and crop lineage under the publication lock. It never replaces existing damaged bytes. Up to 20 selected publications are allowed; each metadata publication is atomic and idempotent. A multi-item repair is not one filesystem transaction and can be retried after interruption. These routes follow the same ingress/workspace controls as other Eval read/configuration operations.

## Retention and quotas

| Artifact class | Policy |
| --- | --- |
| Original/shared/referenced audio, frozen evidence, journals, publication intents | Retain; no automatic or age-based deletion |
| Unknown/unreferenced blob candidates | Report only; retain until provenance and reachability can be established |
| Eval portable archive copies | Existing explicit selection and digest-bound removal; originals and shared sources remain |
| Operational receipts | Warn at 100,000 rows or 256 MiB per store; freeze a selected store for review; no automatic truncation |
| Eval audio | 8 MiB per file, 256 MiB retained WAV quota; warn at 204 MiB |
| Eval immutable artifact collections | 2 MiB per artifact, 2,000 artifacts per kind, including publication intents; batch previews include new intent slots |

`idx_station_actions_status` and `idx_operations_created` are additive indexes for active-action polling and recent operational receipts. No table/payload rewrite, WAL-mode change, or global connection pool was introduced. Pure transport state reads use `ScheduleStore.read_db`; recent receipt reads use `mode=ro` and never create/migrate storage. Index installation occurs only on initialization/write paths. Old schema readers can still read databases containing these extra indexes.

## Workspace report, snapshot, and staged restore

The private CLI requires an explicit spec. It does not discover an active workspace or connect to owners. Use absolute paths to selected SQLite stores and nonoverlapping file trees. Keep SQLite databases and sidecars out of raw file trees. A minimal spec is:

```json
{
  "workspace": {"id": "existing-workspace-id", "generation": 3},
  "stores": [
    {"name": "khipu_programs", "path": "/absolute/workspace/station/programs/programs.sqlite3"},
    {"name": "owner_store", "path": "/absolute/owner/store.sqlite3"}
  ],
  "trees": [
    {"name": "eval", "path": "/absolute/workspace/station/benchmark/evaluation"}
  ]
}
```

The paths above are examples, not discovered installation paths. Include every required owner store, retained media tree, and workspace identity/configuration file tree after reviewing the actual installation. The manifest covers only selected sources; omitted stores, models, credentials, external media, and installed packages are not backed up implicitly.

```sh
python -m khipu.workspace_maintenance report --spec /absolute/spec.json
python -m khipu.workspace_maintenance snapshot --spec /absolute/spec.json --output /absolute/new-private-bundle
python -m khipu.workspace_maintenance restore --bundle /absolute/new-private-bundle --output /absolute/new-staged-restore
```

Reports use read-only SQLite queries and state warning thresholds. Snapshot uses SQLite online backup, preserving committed WAL data in independently frozen stores. Each store carries a hash, timing, watermark and integrity check. File trees carry hashes, sizes and modes and are rechecked after copying. Symlinks, overlapping roots, raw SQLite trees, changing files, oversized selections, and existing output destinations are refused. Recovery has a 20,000-member / 2 GiB aggregate bound and at most 32 stores plus 32 trees. Lock files contain no recovered ownership and are omitted.

Restore verifies the manifest and every member, writes a new staged directory, and verifies all restored hashes. It preserves the workspace identity and generation as evidence. It does not register or activate a workspace, restore process ownership, replay jobs, or claim owner compatibility. Before any separate activation, inspect the selected paths and package cohort, unresolved jobs and publication intents, current grants, owner identity bindings, and the manifest's missing-source limits. Map the staged `stores/<name>.sqlite3` and `trees/<name>/...` back to reviewed destinations rather than overwriting an active workspace blindly.

`atomic_across_stores` is always false. A set of independently consistent snapshots is not one transaction across owners and media. Compare store watermarks, snapshot time spread, source identities and references before relying on cross-store relationships. Interruption before success can leave a partial output after an abrupt process/power loss; verify it and use a fresh destination. Caught failures discard only the newly created incomplete output, never a source.
