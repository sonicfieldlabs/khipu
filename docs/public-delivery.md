# Optional public delivery (D6, unreleased)

The application composes Akousmata's current approved projection and journal
routes. Public-only mode excludes the dashboard and all owner execution routes.
The Participate page and navigation entry have been removed. The local landing
page is Stack, followed by History at `/history`. Public-only mode lands on
History; `/cached-example` remains a compatibility redirect to it. Existing optional intake APIs remain separately
configured; there is no submission page in this dashboard.
Private graph edges are never inferred or disclosed by the public node table.

## Local configuration

The service still binds loopback. Deployment is a separate operator action. Start
with a **new empty private directory outside the served static tree**, a configured
human operator and an actual contact before accepting real submissions:

```sh
khipu --public-only --store /absolute/selected/store \
  --intake-root /absolute/new/private-inbox \
  --human-operator 'NAME SUPPLIED BY OPERATOR' \
  --operator-contact 'CONTACT SUPPLIED BY OPERATOR'
```

The History landing reads the current approved snapshot in bounded pages. It
rechecks approval every 15 seconds while visible and clears displayed records on
request failure or cursor invalidation. A separate, explicitly labelled synthetic
example is available even when no public store is configured. Public playback
consent is tab-local, expires after 15 minutes and resets on reload; it is not an
owner session or a publication grant.

Without intake configuration, cached/approved reading remains available and intake
is unavailable. A test contact is not a public service commitment. Hosted use
requires an explicitly reviewed trusted-host/HTTPS configuration, maintenance and
human response ownership; this local implementation does not silently enable an
internet-facing listener. No wildcard route forwards requests to Oida or GERM.

## Covenant and API

`GET /api/covenant` states the revision, permissions, bounds and operator contact.
`POST /api/sent` accepts only PCM16 WAV (1–2 channels, 8–96 kHz, <=10 seconds,
<=4 MiB). Header and actual PCM payload length are checked with the bounded WAV
reader; unsupported/compressed encodings are refused, not passed to a public
arbitrary decoder. `POST /api/appeal` accepts <=8 KiB UTF-8 text. Both require:

- `Authorization: Bearer <64 lowercase hex characters>`: a private requester
  credential. The browser generates 256 random bits and keeps it in tab-session
  storage, never in URLs. If browser storage is blocked, the page keeps it in
  memory and warns that reloading loses receipt access. Losing it means
  contacting the human operator.
- `Idempotency-Key`: 1–80 identifier characters, scoped to requester and type.
- `X-Artifact-Covenant: artifact-intake/v1`: explicit permission acknowledgement.

Credentials and covenant headers are validated before reading the body. A body
that does not finish within 30 seconds receives 408 without creating a receipt.
SQLite admission, cleanup and submission work runs outside the async event loop.
A matching retry returns the same receipt. Changed payload under the same key
returns 409. `GET /api/receipts/{id}` requires that credential; another requester
receives no receipt. Withdrawal posts to `/api/receipts/{id}/withdraw` and erases
controlled content/results immediately. No audio, transcript, local path or
canonical record is exposed by a receipt. A successful ephemeral session returns
only its owner operation/event linkage, not a fabricated retained record ID.

Sound bodies expire after one hour; normal completion/withdrawal removes them
sooner. Private receipts and appeal text expire after seven days. A five-second
cleanup loop runs while serving; startup and access repeat cleanup after downtime.
A transient filesystem or SQLite cleanup error is logged and retried on the
next sweep. Physical deletion cannot run while the service/host is stopped. The owner keeps
its separate content-free operation journal under its own policy; submitted sound
and reports are excluded from that journal. This is not listening-behavior analytics.

At most 20 sound files and 1,000 unexpired receipts are admitted. Rate counters
allow 60 requests per minute per transient network digest and 300 globally;
addresses are keyed-hashed, never stored directly, and counters expire within two
minutes. Forwarded-client headers are not trusted. Behind a proxy, requests share
the proxy's bucket unless an independently reviewed edge admission policy exists.
No built-in application access log records bearer credentials or request bodies;
configure external access logs separately before hosting. Rate/size/storage
failures remain explicit and do not start computation.

## Explicit local execution and human appeals

Install candidate Oida with its `oida.delivery_client` adapter in the operator
worker environment. The web reader does not need Oida to serve projections or
acknowledge intake. On the same host, the worker supplies its own generated spool
path to the fixed loopback gateway; visitors cannot supply a path or endpoint.

```sh
python -m khipu.delivery_worker --root /absolute/private-inbox \
  --operator 'CONFIGURED HUMAN' --contact 'CONFIGURED CONTACT' list
python -m khipu.delivery_worker --root /absolute/private-inbox \
  --operator 'CONFIGURED HUMAN' --contact 'CONFIGURED CONTACT' \
  approve RECEIPT_ID --oida http://127.0.0.1:8766
```

This is an operator-approved single job, not an unattended scheduling service.
The worker lock prevents parallel approval. Oida's existing gateway, active
covenant, operation receipt and cancellation gates remain authoritative. The
adapter fixes incognito, ephemeral delivery, no recognition, no permanent memory
and no raw storage. Delivery cannot enter owner recent history or the normal
completed-event broadcast, even when ordinary incognito history is enabled.

Withdrawal/expiry signals Oida cancellation and fences the relay result. A late
worker completion cannot resurrect it. A crash or disconnected owner leaves an
uncertain outcome; `recover` under the exclusive worker lock marks unfinished
processing uncertain. It does not retry, declare completion or roll back the
owner. Reconcile the content-free owner operation before a deliberate new request.
No exactly-once provider execution guarantee is implied by a receipt.

The `list` command shows private pending appeals to the local operator. The human
uses `answer RECEIPT_ID --response-file FILE` with their configured attribution.
No agent or automatic classifier resolves appeals. Withdrawal erases both the
appeal and response; acknowledgement and response remain separate states.

## Evidence and limits

D6 uses installed local packages, synthetic WAV inputs, the real Oida stub owner,
current projection/revocation checks, restart/cancellation fixtures, a bounded
load/soak run and desktop/mobile-viewport browser checks. These establish delivery
and record behavior. They do not establish public hosting, a real human contact,
physical-device capture, neural quality or completion of every paper-demo case.
The separate demonstration manifest records those gaps explicitly. D7 still owns
release pins and the journal handoff.

## Which exporter (15 September 2026)

Three scripts export, and they are not interchangeable. `export_observatory.py`,
below, builds the Central's own cached HTML reader from host-approved
projections. `scripts/export_publication_case.py` and `scripts/export_history.py`
produce the `centaur/publication-case/v1` and `centaur/history-export/v1`
bundles a replay reader consumes; see
[contracts](contracts.md#publication-case-centaurpublication-casev1). The Station
never reads the cached reader.

Case exports require a new output directory,
exact v2 audio authorizations and, for editorial delivery, a content-bound operator
decision. Public exports use only Akousmata's approved metadata projection under
`centaur/publication-metadata/v1`; that is not a Station case-import contract.
History export is local-only until its separate sharing approval workflow is
implemented. See [the current export contracts](contracts.md). These changes do
not retroactively authorize or rewrite any existing release.

## Local approved Observatory artifact

Build `npm run build:artifact`, then run the read-only exporter:

```sh
PYTHONPATH=src .venv/bin/python scripts/export_observatory.py \
  --store /absolute/approved-store --out /absolute/new-artifact \
  --reader dist-artifact --expires-at 2026-09-19T00:00:00Z
```

Choose an expiry within the permissions for the approved material. The exporter
opens SQLite with `mode=ro` and `query_only`, consumes the existing Akousmata
`public_page` projection, and creates no records, derivative permissions or
publication grants. It rejects an existing destination. A new staging directory
is hashed and renamed on the same filesystem, so an incomplete export is never
served as the artifact. The cap is 1,000 records / 4 MiB, with 25-row reader pages.
The reader reuses `bundle.ts`'s public-record validator and bounded response reader.

Current public grants authorize selected metadata fields only. Therefore this
artifact has **no graph edges or spectral derivatives**: it must not infer a
lineage grant or reinterpret private derivative retention as public distribution.
The public projection's approved provenance/consent fields travel unchanged.
Native spectra, source paths, private endpoints, prompts, configuration snapshots,
and agenda configurations are excluded. Spectral public views remain unavailable
until Akousmata has a separate public derivative-grant contract. No fabricated
synthetic run receipt is inserted into a real-store export.

The versioned manifest records content and reader-asset hashes, creation and
expiry times, scope and withdrawal limits. The reader checks the data hash and
refuses expired content at load, after tab visibility changes, and while open.
This detects corruption; an unsigned manifest is not an authenticity signature.
It cannot recall downloaded copies. For withdrawal, revoke the owner grant,
rebuild into another new directory, replace the hosted artifact through the
separately authorized release procedure, and purge the host's caches. Previously
downloaded files remain outside that control. These commands create local files only;
uploading, embedding and hosting require separate release authorization.

The artifact contains no owner application routes or controls. Central's existing
`--public-only` boundary continues to omit all owner routes, including the new
private evidence inspector.

The private Planetary view uses a bundled Natural Earth 1:110m land outline
(public domain; https://www.naturalearthdata.com/about/terms-of-use/). Source:
https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_110m_land.geojson.
Coordinates are never inferred from a source name. Unlocated observations remain
in the evidence inspector with their declared coverage, clock and freshness.
