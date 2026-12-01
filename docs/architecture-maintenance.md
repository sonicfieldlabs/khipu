# Maintained boundaries and compatibility

Run and program request contracts live in `run_contracts.py` and
`program_contracts.py`. Their validators are pure: they do not call owners,
create stores or start workers. `control` and `programs` re-export the exact
classes so existing imports and legacy package aliases retain class identity.
`RunService` still owns effectful preflight, retention and budget observations;
`run_planning.project_preview` assembles the existing plan wire body from those
observations and an explicit timestamp. Persistence and execution remain in
their owning services.

`owner_operations.py` defines accepted identity, declared status/cancel routes
and settlement interpretation. `owner_adapters.poll_owner` performs those
bounded calls through an injected transport. Cancellation is recorded before
status polling. Capture status is deliberately not polled because it renews a
lease. `transport_lifecycle.py` holds pure mode/epoch, late-cancellation and
dispatch-failure decisions. Transport retains locks, durable receipts, admission
context and coordinator effects. Unknown acknowledgements remain unresolved.

The frontend uses `ownerContracts.ts` for shared job, research receipt and
execution-row projections. Unknown statuses remain strings; a completion label
does not bypass worker/receipt settlement. Large or owner-specific evidence
payloads remain validated by their existing read contracts rather than assigned
invented exact schemas.

Generation form state remains in `GenerationPanel`; `useGenerationJobs` owns
retained IDs, job polling and library refresh, and `GenerationJobs` renders
statuses/cancel controls. `ResearchArtifacts` owns evidence presentation and
expanded note reads, while `ResearchPanel` retains job selection, submission and
disclosure lifetimes. Its old named export remains available. `SessionHistory`
owns index selection, revision/collection paging and the private detail read;
`ExecutionReader` renders that admitted page. Private readers remain on the
existing leases, workspace fences and visibility rules. Shared backoff/error
normalization in `readLifecycle.ts` does not own or weaken those boundaries.

## Pruning decisions

| Surface | Current decision and consumers |
| --- | --- |
| Obsolete akousma/akousmata 0.8.1 wheels | Removed from the active source tree; exact bytes retained in earlier source snapshots. Current pins, locks, licenses and selected wheels are unchanged. Dated references remain intact. |
| Station `panels/SignalsPanel.tsx` | Retained: Khipu's Station tests import it, and an embedding's vendor script explicitly selects it. No deprecation or deletion is justified while those consumers remain. See [Station port boundary](../web/src/station/PORT-BOUNDARY.md). |
| `capability_dimensions.py` | Reference/fixture code, not integrated with the live capability catalog or admission. It and its tests remain; owner catalogs and operation policy answer current execution availability. |
| `evidence_bundles.py` | Compatibility entry point to the unchanged historical fixture under `compat/evidence_bundles.py`. Its contract, warning and old imports remain. Oída owns runtime evidence and disclosure. |
| CLI-only workflows | Retained; entry points and ownership are indexed below. |
| Legacy aliases, frozen resources, dated reports and notices | Retained for existing consumers, reproducibility and attribution. |

## Operator-only entry points

These are explicit workflows, not unused web modules. Running them has its own
scope and input requirements; listing an entry point does not execute it.

| Module/tool | Invocation or consumer | Ownership |
| --- | --- | --- |
| `adoption.py` | Workspace launcher adoption commands documented in [workspaces](workspaces.md) | Staged source-preserving workspace adoption |
| `benchmark/pilot_preflight.py` | `scripts/check_eval_pilot.py`, [pilot guide](benchmark-system/pilot-preparation.md) | Private-file preparation diagnostics; no model execution |
| `trace_export.py` | `scripts/export_publication_case.py` and trace tests; [contracts](contracts.md) | Explicit frozen operational trace projection |
| `media_packaging.py` | `scripts/export_publication_case.py`; [public delivery](public-delivery.md) | Approved package and media selection |
| `delivery_worker.py` | `python -m khipu.delivery_worker`, [public delivery](public-delivery.md) | Explicit delivery inbox processing |
| `workspace_maintenance.py` | `python -m khipu.workspace_maintenance`, [recovery](storage-recovery.md) | Selected-store reports, snapshots and staged restore |

No current acceptance result implies retirement of historical `telar`,
`listeningstackweb`, `TELAR_*`, `X-Telar-*` or `telar/centaur` identifiers. No
dated provenance or frozen artifact is rewritten by this maintenance.
