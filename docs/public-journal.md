# Public journal (unreleased)

With an explicit store, `GET /api/public/journal` and `/api/public/snapshot` compose
Akousmata's existing publication grants. No owner events, operation receipts,
private counts or raw records are copied into public responses. This journal
represents permitted canonical records; it does not publish the private Oída
operation stream or invent grants from record consent.

Responses use `listeningstackweb/public-journal/v1`, `audience: public`, an `epoch`,
`offset`, `high_water_offset`, `has_more`, and `entries` containing offset/record
pairs. Limits are 1–200. Save `(epoch, offset)` after applying a page. Resume replay
with `epoch` and `after=offset`. To paginate a consistent snapshot, also pin
`at=high_water_offset` from its first page. New grants can append beyond that
watermark without changing the snapshot. Repeated reads are idempotent; process
restart preserves the journal and cursor. Consumers deduplicate by epoch/offset.

All policy checks, canonical reads and projection updates share one SQLite
transaction in application-owned `listeningstackweb_journal*` tables. The canonical
record and grant tables remain owned by Akousmata. Current policy is checked on
every replay. Revocation, source edits invalidating a grant, or changed projected
content purge stale journal rows and rotate the epoch. Existing readers receive
HTTP 409 and must clear their old view and obtain a new snapshot. Revoked identifiers
are not replayed as tombstones. A missing stored offset also rotates the epoch;
a future offset or an identity-free resume is rejected. An empty permitted set is
an empty journal; an unavailable store remains an error.

This is a current projection journal, not an immutable public archive. Unobserved
transient grant changes between reads are not recorded. Policy checks are current
at the read transaction; an already-downloaded response cannot be recalled.
SQLite backups/WAL handling follow the selected store's existing requirements.
No separate owner-to-public relay, public deployment, streaming subscription or
retention automation is enabled by this change.

The Publishing panel loads a bounded snapshot on explicit Refresh journal. It
clears the previous view before reading and on disconnect/error. Disconnect aborts
the request and rejects late responses. A policy change mid-pagination asks for a
fresh snapshot. The panel displays up to 5,000 records and has native keyboard
buttons and a status announcement. It is a checked snapshot, not a claim of a live
subscription. The cached synthetic example remains a separately labelled export.

Verification covers restart/reconnect, fixed-watermark pagination while adding
records, repeat reads, concurrent reads, gaps, revocation, stale source grants,
private-field exclusion and unavailable stores. Browser checks cover keyboard
refresh/disconnect, revoked content removal and rejection of a delayed response.
