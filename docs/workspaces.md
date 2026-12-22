# Khipu workspaces

Workspaces isolate Khipu's listening state, Akousmata records, Oída state and
audio, and GERM output. The immutable workspace ID is the authority boundary; the
editable slug and display name are labels. The paid-trial directory is configured
separately and remains one global ledger across every workspace.

The private root defaults to platform application data and may be set with
`TELAR_WORKSPACES`. The former `LISTENINGSTACK_WORKSPACES` spelling remains
readable during the compatibility window. Each `centaur/workspace/v1` manifest declares contained
relative paths. External roots must be explicit absolute `read_only` or
`exclusive_write` declarations. Validation refuses traversal, symlinks, aliases and
overlapping writable roots. Testing and Manual are reserved on first launcher
configuration. Manual begins empty.

## Development launcher

Copy `scripts/stack.example.toml` to a private path and replace every placeholder.
The repository ignores `scripts/stack.toml`; an application-data location is
preferred. Set each repository's interpreter explicitly when the checkouts use
separate virtual environments; `python` remains the fallback for shared environments.
Commands never put secrets in argv or logs.

```sh
python scripts/stack.py --config /private/path/stack.toml status
python scripts/stack.py --config /private/path/stack.toml start --workspace testing
python scripts/stack.py --config /private/path/stack.toml switch manual
python scripts/stack.py --config /private/path/stack.toml stop
```

The launcher starts Akousmata, GERM mock, Oída stub and Khipu on distinct loopback
ports. It sets offline model policy, disables cloud discovery, and checks the exact
workspace ID, generation and owner-derived storage fingerprint before publishing
`active.json`. A port that merely returns HTTP is a conflict. Process receipts bind
PID, start token and command identity, so Stop does not kill a reused PID or unrelated
service. `status` is read-only and does not initialize stores.

### Optional local planner

Set `planner_enabled = false` above the first table in the private launcher
configuration to leave the planner stopped on the next start. The launcher
ignores its manifest, interpreter, checkout and port while disabled. Oída,
MOSS, the independent Omni speech specialist and AKOÚŌ remain available
under their own configurations. A run pinned to the planner still requires
it. No other provider is substituted. To restore the planner, set the flag
to `true` with a valid manifest and port and restart. Omitting the flag
preserves the previous behavior for existing configurations.

### Startup timing

Each service normally has 25 seconds to prove readiness. Oída verifies specialist
files before serving its identity. If a large deployment on external storage
needs more time, set `oida_startup_timeout_seconds = 180` in `[runtime]`. The
launcher accepts whole seconds from 25 to 300. Only Oída gets the extra time.
The Workspaces page extends its 90-second restart watch by the same amount.
All workspace and deployment checks still apply.

In a supervised stack, Browser Open records `pending.json` and launches one detached
`stack.py switch` request. The launcher holds the cross-process switch lease, refuses
unsettled work, stops only receipt-owned children, verifies the target, then publishes
a fresh generation. The Workspaces page also exposes Restart Khipu for restarting
the current workspace on demand. The page reloads when the new generation is served;
if the launcher is unavailable, Open remains a pending request and explains that
manual launcher action is required. A failed start keeps the pending receipt and
attempts to restore the last verified generation. Unknown remote outcomes still
require human review.

Every browser mutation carries its expected workspace ID and generation. Khipu
rejects stale tabs, and writable owners verify their binding token at the final
mutation boundary. Read-only summaries use bounded SQLite reads and report missing,
locked, corrupt and unsupported states without creating stores.

## Capture sources

Oída decides what may be captured, from a manifest the operator writes into the
workspace. When `<workspace>/oida/capture-sources.json` exists, the launcher
points `OIDA_CAPTURE_SOURCES` at it; an absent file leaves the variable unset and
means no configured sources.

Generate it from the packaged world-radio catalogue:

```sh
python3 scripts/generate_capture_manifest.py \
  --workspace-oida "/absolute/workspace/oida" [--probe] [--dry-run]
```

Each entry carries the operator attestation and that station's own terms in
`consent_ref`, and Oída validates every entry against its `CaptureSource` model
when it loads the file. `--probe` makes one bounded request per station to learn
its codec and whether it currently resolves, writing the result back into the
catalogue; a station that does not resolve is written with `consent: unknown`,
so it appears as a candidate rather than a ready source. Registrations that are
not radio, such as a local input device, are preserved.

Radio capture is temporary. Oída requires a `public_radio` network policy, which
routes the stream through its guarded fetcher, to be `temp_only` or
`research_sample`, so the `--durable` flag refuses and explains that permitting a
durable library copy of radio is a change in Oída's own contract rather than a
different manifest. `--research-sample <id>` (repeatable) with
`--research-attestation-file <path>` opts named stations in to research samples: the
exact listened input, kept by Oída in the workspace's Oída folder, local only, and
deleted when `--research-ttl-seconds` elapses (default and maximum 30 days). The
script never supplies the attestation. Regenerating the manifest rewrites every
station's `consent_ref` from the script's current wording; to opt one station in to
an existing manifest without restamping the others, edit that entry's `retention` and
`research` only.

## Adoption

An inventory is private JSON using `centaur/adoption-inventory/v1`:

```json
{
  "contract": "centaur/adoption-inventory/v1",
  "sources": [
    {
      "role": "akousmata",
      "path": "/absolute/legacy/store",
      "admit": true,
      "authority": "akousmata"
    }
  ]
}
```

Use `admit: true` only for the selected canonical source of that role. Other sources
are copied under Testing's labelled `legacy/` archive with original authority.

```sh
python scripts/stack.py --config /private/path/stack.toml adopt \
  --into testing --inventory /private/path/inventory.json --dry-run
python scripts/stack.py --config /private/path/stack.toml adopt \
  --into testing --inventory /private/path/inventory.json --apply
```

Dry-run reports file and byte totals, SQLite integrity, file-URI references, source
authority and proposed canonical/archive treatment. Apply refuses active, leased,
previously adopted or nonempty targets. For a canonical SQLite store it byte-copies
the main database and any committed WAL into private staging, opens only that staged
bundle, and writes a clean SQLite backup. It validates staged databases and other
bytes, rehashes each source, and replaces the workspace through a staged directory
with rollback. Legacy archives retain their exact database and sidecar bytes. Sources
are not moved or opened by SQLite. The private receipt retains source digests and
exact paths; exports and UI summaries do not.

The one-time browser migration copies old drafts into Testing only, sanitizes live
grants, preserves backup values, and writes a consumed marker. Generation and research
jobs are keyed by immutable workspace ID. Manual and project contexts do not inherit
browser state, owner grants, records, credentials or paid enablement.

Legacy `--store` startup remains available with `workspace: null`. It has reduced
isolation and no generation switching. `--store` and `--workspace` are mutually
exclusive. The historical installed stack can continue on its own ports and roots;
the development launcher reports conflicts and never takes them over.


## Lifecycle and summary review

Every supervised restart creates a fresh generation. Until all required owner
identities verify and the supervisor publishes that generation, Khipu permits
retained reads but refuses mutations, owner dispatch and scheduler ticks. Old
browser generations cannot mutate the restarted runtime.

Start, stop, switch, archive and adoption share the operator lifecycle lock.
Archive and adoption retain the workspace writer lease through publication.
If an owned process cannot be stopped, its receipts and inherited lease remain
available for recovery; the launcher does not claim a successful empty stop.

Read-only summaries count the canonical Akousmata table. A nonempty SQLite WAL
is reported as `wal_pending` with no count, preserving source sidecars instead
of silently displaying an older main-file count. Missing, unreadable, busy and
unsupported stores have distinct summary states in the page.
