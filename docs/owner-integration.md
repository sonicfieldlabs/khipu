# Owner health and recovery

The supervisor owns Khipu (internally named `station`), Oída, GERM and
Akousmata child processes. Startup requires the selected workspace generation;
owners also prove their binding. A matching PID/start token/command digest means
`owned_alive`, not successful inference. Stop/recovery authority applies only to
those recorded children, not arbitrary processes occupying a port.

Cosmoaudition is an external observation service. Its configured connection now
appears separately with `management: external`, `health: not_observed`, no
workspace binding and no supervisor restart authority. Missing or stale signals
must retain their typed states; neither process existence nor zero is a fallback.

Optional ACE and research manifest paths must be existing absolute files in the
supervisor configuration. `germ_research_profile` is `general` unless explicitly
set to `noncommercial_research`. Ambient deployment variables and the ambient
Cosmo owner URL are removed before constructing the selected environment.
Deployment shape is checked before queueing; artifact digests are checked again
inside the provider. A structural preflight is not a successful load.


Process health and structural preflight do not establish live inference. Verify
selected workspace bindings, installed artifact identity, refusal, cancellation
and recovery separately for each exact deployment. Keep operational evidence
outside the repository.

## Owner approval for a portable encounter

A local operator can request `POST /api/owner/station/auditum/export` with
`akousma_id`, `audience` (default `editorial`), and `projection` (default
`redacted`). Managed deployments require the active workspace headers for
creation and download. Oída must confirm visibility and return the current
research registry. Research samples never supply portable audio.

Keep the owner's decision outside the repository, under the active workspace's
`station/auditum-reviews/{record_id}.{audience}.{projection}.json`. The owner
reviews the actual content before setting `approved` to true. The request
cannot supply this decision. Include the following fields in the JSON object.

* Bind `record_id`, `audience` and `projection` to this single export scope.
  Compute `record_sha256`, `overlays_sha256` and `attestations_sha256` with
  `khipu.export_safety.digest` on the original record, the ordered result of
  `store.list_overlays(record_id)`, and the ordered attestation objects.
  An empty list still needs its digest.
* List reviewed top-level record keys in `fields`. Editorial exports need
  every original key and a `reviewer_group` with a current Akousmata editorial
  grant. A public export uses only the selected fields of the current public
  grant and excludes lineage attestations. Full local copies require explicit
  `owner_disclosures` approval set to true.
* List only approved profile IDs in `reviewed_profiles`, feature hashes in
  `approved_feature` and exact media descriptor hashes in `approved_external`.
  Compute descriptor hashes with `auditum.sha256_jcs_hex`. An omitted list
  approves nothing. Audio needs a separate current release matching the record,
  audience and content. Set `require_audio_release` to true to refuse an export
  when this authorization is missing.

The default response includes a download URL. GET and HEAD recheck the receipt,
current owner decisions and file digest. Changes require a fresh export.
Use `format` set to `binary` for direct delivery without a stored copy.
Withdrawing permission cannot recall an already downloaded copy.

## Portable Auditum v1.0-draft3 exports and local GERM handoff

Khipu pins the `v1.0-draft3` local cohort (`auditum 0.3.0`, `akousma 0.13.0`,
`akousmata 0.12.0`, and `akouo-contract 0.13.2`). Existing Station publication
and legacy ZIP exports stay unchanged.

For `audience` set to `public`, Khipu emits the sanitized disclosed `summary`
(or `subject`) from the granted public field policy as `encounter.subject`.
When those fields are ungranted, empty, or match an ungranted asset identifier,
record digest, media digest, or `file:` URI, `encounter.subject` falls back to
`"Public encounter"`.

Local owner and GERM callers have three additional loopback-only routes under
`/api/owner/station/auditum/`, each enforcing the same local ingress,
same-origin, non-agent, active workspace generation, owner approval, review
chronology, attestation, and consent checks:

* `GET` and `HEAD /api/owner/station/auditum/records/{akousma_id}` stream a
  single authorized `.auditum` archive directly without creating a legacy ZIP
  or persisting a copy. Query parameters accept `audience`, `projection`,
  `include_audio`, and `require_audio_release`. Use
  `POST /api/owner/station/auditum/export` with `format` set to `binary` when
  supplying `lineage_attestations`.
* `POST /api/owner/station/auditum/session-weave` exports selected
  `akousma_ids` and `run_ids` as a schema-valid `auditum.collection/1`
  (`collection_kind: "session_weave"`) verified with
  `auditum.validate_collection()`. The default `missing_member_policy` is
  `fail_closed`. Interrupted, incomplete, or chronologically inconsistent runs
  and unauthorized records are always refused with HTTP 409, and non-local
  audiences shield absent identities and strip private fields. Set `format` to
  `collection` to download the raw JSON manifest.
* `POST /api/owner/station/auditum/germ-handoff` authorizes one encounter
  (`.auditum`) or a session weave (`auditum.collection/1`) before posting it as
  `multipart/form-data` (`file` part plus `mode` field: `prompt`, `sound`, or
  `both`; session weaves require `mode: "prompt"`) to an explicit loopback
  HTTP `germ_url` (`127.0.0.1`, `localhost`, or `[::1]` with an explicit port
  and path, no credentials, query, fragment, proxy use, or redirect following).
  For a weave, each present member travels in a repeated `member_files` part
  using the exact archive approved for that export. The complete multipart
  request is limited to 64 MiB. A missing approval stops the entire handoff.
  An optional owner-supplied bearer token (`X-Germ-Authorization` header or
  `germ_token` field, held in memory only and never stored or logged) is
  forwarded as `Authorization: Bearer <token>`, alongside active
  `X-Khipu-Workspace`, `X-Khipu-Generation`, and `X-Khipu-Binding` headers.
  In workspace mode Khipu derives the binding from the active workspace,
  generation, and resolved GERM output directory. A conflicting caller
  binding returns HTTP 409 before export.
  Audio-only refusal layers carry `gate: "media_release"` and media-scoped
  `control_ids` (`media.release.withheld` or `media.export.ephemeral_local`).
  Unreachable local GERM instances return HTTP 503 with a clear retry or
  download message.

The Export Auditum dialog exposes **Download `.auditum`**, **Download session
weave**, and **Send to GERM** alongside the existing legacy ZIP button.
