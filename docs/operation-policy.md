# Owner operation and child environment policy

Since October 2026. This is a source/fixture contract; it does not qualify models, spending, capture devices or a deployed service.

## Admission and ingress

`src/khipu/operation_policy.py` enumerates complete HTTP method/path templates, with explicit alternatives for dynamic actions and interventions. It covers the real owner routers, including the optional workspace router and package HEAD route. Unknown operations are unavailable; adding a route or action requires a policy entry and a regression case.

- `read`: bounded inspection or validation, including POST previews that create no work.
- `configure`: saved settings, drafts and metadata; credentials and spending controls additionally require local ingress.
- `work`: model execution, source/network queries, capture, synthesis, indexing, imports and artifact creation. Transport admission precedes endpoint validation/owner I/O, with workspace activation, pause/stop and unsettled-action checks.
- `cancel`, `control`, `reconcile`: execution control and settlement; cancellation remains accessible while admission is held.
- `self_admitted`: Eval campaign start/resume and study start. Their existing durable participant owns admission; the HTTP boundary does not admit a second time.
- `lifecycle`: workspace open/restart. The existing supervisor owns generation changes, writer leases and unsettled-work checks; these are not listening/generation dispatch.

A fork saves a draft. Resuming a chain can launch execution and therefore requires admission. Radio preview is a work-producing GET: workspace clients must supply the current `X-Khipu-Workspace` and `X-Khipu-Generation` headers, as they do for mutations.

Tailnet normalization runs before admission and workspace middleware. Local-only authorization accepts an actual loopback peer or a trusted server-side loopback marker, never a caller-supplied header. Explicit unknown ingress and failed runtime discovery are unavailable for sensitive controls. Trusted Tailnet sessions retain permitted reads and ordinary controls.

The shared local-only rule covers reasoning credentials, trial budget edits, audio provider probes, TypeSafe protocol qualification, routing cost configuration and cost reconciliation. It also covers the LISTENING.md file controls that bind later operations: declaring or withdrawing scoped authority, adopting or revoking a revision, material-use grants, and Station's inscription sharing switch (13 October 2026). UI controls use the shared runtime read and remain unavailable until loopback ingress is established. The owner remains responsible for provider credentials, pricing and budget enforcement; transport admission does not authorize additional spending.

## Owner receipts and settlement

`owner_operations.py` declares identity and allowed status/cancel paths. Transport records owner, original operation path, creation time, operation/job/capture identity and settlement kind. It persists no request payload, credential or provider response body in this ledger.

| Work | Identity / status | Cancellation and settlement |
|---|---|---|
| Oída routing jobs and synchronous decisions | Request `request_id` retained before dispatch; response `id` must agree; `/reasoning/workspace/routing/jobs/{id}` | Exact job cancellation; queue terminal status requires `finished_at`. Owner interruption remains `needs_review`. A synchronous decision response is returned after its queue wait. |
| Akousmata acoustic backfill | Returned job `id`; find that exact ID in `/api/acoustic/status` | `/api/acoustic/jobs/{id}/cancel` only requests cancellation. Terminal job state plus `finished_at` establishes settlement. A missing job does not. |
| GERM job submission/render/research | Each returned `job_id`, including every member of a render batch; `/jobs/{id}` | Existing GERM receipt/worker-settlement contract remains authoritative. Batch receipt binding holds the admission lock so a completed first job cannot hide an outstanding sibling. |
| Oída reasoning jobs / listening operations | Reasoning job ID or caller-supplied operation ID | Only the corresponding owner job/operation route is polled or cancelled. A listening-operation cancellation status alone is not worker settlement. |
| Oída capture | Returned capture ID | Confirmed stop settles capture. Transport does not poll capture status because that renews the capture lease. |
| Acoustic query, TypeSafe qualification, model load/reboot | Synchronous owner call, tracked during execution | A completed response settles the call. Timeout or ambiguous async acknowledgment stays visible for review. These contracts expose no per-request cancellation handle; transport does not invent one. |

Malformed/conflicting identities never authorize cancellation of another job. Unsupported or lost identifiers remain visible for operator review. Existing receipts without the new settlement field retain the declared legacy GERM/Oída reconciliation paths; no stored receipts are rewritten or deleted by this change.

## Child environments

`Supervisor.environment(..., owner=...)` is mandatory for each spawn. Each child receives process essentials plus its explicit workspace/runtime allowlist. Unknown ambient credentials, Python injection variables and stale managed aliases are excluded.

- `[credentials]` becomes `OIDA_REASONING_*_API_KEY` only in Oída. Oída authentication-token aliases also stay with Oída.
- GERM alone receives its supported Stability/Google/Gemini environment keys.
- Hub tokens reach only Oída and GERM, and only when model downloads are enabled. Planner manifests reach only Oída and the planner.
- Only Khipu receives launcher/config paths. Shared workspace IDs, generations and owner origins remain consistent; GERM audio roots required by Khipu's resolver remain available to Khipu.
- Canonical model paths, model/runtime controls and host restrictions have explicit owner allowlists. Unlisted custom ambient settings require a reviewed policy addition rather than broad inheritance.

This controls launcher inheritance, not operating-system access between processes running as the same user. Owner-managed secret stores and owner `.env` loading retain their existing authority. No operator credential is read back, rotated or rewritten during fixture qualification.

## Verification and extension

`test_operation_policy.py` compares policy coverage with actual router registration and exercises every work alternative under pause, stop and stale workspace activation. It also checks stale browser generations, local-only denials, Tailnet cancellation and Eval self-admission. `test_owner_operations.py` exercises accepted jobs, lost acknowledgments, invalid IDs, cancellation, interruption, batch settlement and the admission race. Launcher tests intercept `Popen` with synthetic credential canaries. Mounted React tests cover loopback, Tailnet, unknown, unavailable and pending runtime discovery.

When extending an owner operation, declare its HTTP effect and ingress rule, review the owner's actual response/cancellation contract, add identity/settlement handling if asynchronous, and test both denied dispatch and an ambiguous outcome. A route name is not a work classifier, and a cancel acknowledgment is not a settlement receipt.
