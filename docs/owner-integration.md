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
