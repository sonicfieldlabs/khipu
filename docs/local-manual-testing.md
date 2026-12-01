# Local manual testing

These are the checks a person runs on a local Khipu checkout. They separate
interface and orchestration evidence from model, perceptual, hardware and
private-network evidence.

Use the [current operator guide](operator-guide.md) before the manual matrix.
Check the selected SDK artifacts, workspace bindings, routing limits, source
permissions and partial recovery state against the actual candidate. Automated
results do not establish live providers or physical audio behavior.

## 1. Prepare and verify

From the Khipu checkout:

```sh
uv sync --locked --group build --no-install-project
uv run --no-sync python scripts/check_toolchain.py
npm ci
npm run lint
npm test
npm run build
uv sync --locked
uv run --no-sync ruff check src tests scripts
uv run --no-sync pytest -q
uv run --no-sync python scripts/check_khipu_naming.py
```

For a clean source or packaged install, follow the
[manifest-generated cohort guide](local-packages.md). It verifies all three
local wheel hashes against the lock and checks installed package bytes. Do not
reuse the older dated wheel examples for a current qualification run.

Also invoke the declared legacy command once while it remains in the compatibility
window; new operator instructions and automation should use `khipu`.

## 2. Read-only browser smoke

```sh
uv run --no-sync khipu --port 5188
```

Open <http://127.0.0.1:5188/stack> and verify:

- the document and header say Khipu;
- the page explains that owner controls are not enabled and links to History;
- History opens and its empty state is legible;
- Public History reads only the approved public projection; with no public store,
  it explicitly reports that absence and still offers the synthetic example;
- opening the synthetic example exposes its cached provenance and expiry;
- public playback requires explicit tab-local consent and locks on reload;
  this consent does not enable owner routes or grant access to private media;
- there are no failed owner API requests or errors in the browser console;
- the same route remains usable at a narrow mobile viewport.

Stop the process with Ctrl-C.

## 3. Supervised-stack smoke

Copy `scripts/stack.example.toml` to a private path outside the repository and
replace every placeholder. Use disposable `operator_root` and `trial_root`
directories for a clean acceptance run. Keep Oída `stub` and GERM `mock` unless
the purpose of the test is explicitly to qualify different owner profiles.

```sh
uv run --no-sync python scripts/stack.py --config /private/path/stack.toml status
uv run --no-sync python scripts/stack.py --config /private/path/stack.toml start --workspace testing
uv run --no-sync python scripts/stack.py --config /private/path/stack.toml status
```

The second status must show one active Testing workspace and four receipt-owned,
alive processes: Akousmata, GERM, Oída and Khipu. Open the configured Khipu port
and verify:

- Workspaces, Stack, Monitor, History and Observatory are present;
- Stack waits for a concrete source before requesting an effective plan preview;
- Quick Setup explains why Run is unavailable before a source is chosen;
- Monitor renders its idle state without failed requests;
- History and Observatory render their empty-workspace states;
- the browser console has no errors or warnings after each route change.

Exercise workspace switching only with disposable roots. Confirm that opening
Manual creates a new generation, reloads the page, and does not carry Testing
records or browser grants into Manual. Switch back to Testing and verify another
fresh generation. Always finish with:

```sh
uv run --no-sync python scripts/stack.py --config /private/path/stack.toml stop
uv run --no-sync python scripts/stack.py --config /private/path/stack.toml status
```

The final status must show no owned processes alive.

## 4. Evidence boundaries

Physical-audio follow-up: the intended input is the built-in Mac microphone.
Recording and audible output testing are deferred; choose and confirm an output
device before that session. Software acceptance does not establish this hardware path.

### Focused regression procedure

Use the revised GERM checkout together with Khipu. Record-detail replay now uses
the bounded exact-memory lookup, not the complete Library projection. An older
GERM without that endpoint leaves the record readable but reports replay unavailable.

1. Upload a synthetic waveform, run signal-only listening with preserve mode,
   and open its retained History record. Replay must name explicit memory lineage.
   Restart the supervised stack and verify the same record and replay key.
2. Exercise temporary-buffer and non-preserve modes separately. Inspect the actual
   custody receipt: `declared_buffer` and `unverified` do not prove physical deletion
   or an enforced TTL. An external original is not deleted by these modes.
3. Run a Chain and Loop whose names contain an audio filename. Export the populated
   workspace with `scripts/export_history.py`. Exported names must be neutral type
   labels, stopping prose must be marked omitted, and private source labels must not
   appear. Check the bundle against the Station reader without publishing it.
4. Enable playback, test offline failure and recovery, and switch workspaces with
   requests in flight. Failed or obsolete requests must not unlock playback.
5. Visit Stack and then History without reloading. Observe at least one 15-second
   polling interval: Stack-only Library/catalog polling must stop while the shared
   monitoring feed remains available.
6. In a separate disposable public store, approve a synthetic record, confirm its
   summary appears, revoke it, and refresh. The record must disappear. No private
   fields or owner navigation may appear. Repeat at a mobile viewport.

### Isolated packaging

The release builder requires a clean tagged source and a **new external output
directory**. It clones that exact commit into a disposable detached checkout, runs
`npm ci`, installs the locked Python build group, and builds with that checkout's
interpreter. It verifies unchanged source bytes and embedded frontend equality
before publishing the complete directory. The bundle now includes the three vendored
owner wheels as separately checksummed install inputs.

Existing release directories, Git tags and submitted Station bundles are immutable inputs. A disposable tagged fixture can qualify the builder without
claiming that working-tree changes are already released.

This route proves local packaging, navigation, owner binding, fresh-workspace
startup, mock/stub orchestration and browser presentation. It does not prove
model quality, human hearing, physical input/output, live radio availability,
paid-provider operation, perceptual results, or second-device Tailnet access.
Those require separately labelled checks with the intended owners, hardware and
network path.

## Read lifecycle

The automated contract is described in [Read lifecycle and verification](read-lifecycle.md). For manual acceptance, navigate across Stack sections with an unfinished draft and an accepted run, confirm that the draft survives and run status continues, and inspect the network panel for optional reads only in the selected section. Hide the tab and confirm that periodic reads suspend. On return, evidence must be checked again.

With a valid read delayed for twelve seconds, verify that Eval lists finish loading without a replacement poll aborting them. Dataset selectors disclose metadata only; open the selected dataset before inspecting its audio evidence. A revoked linked owner grant must withhold both selector and deep evidence.

The asset status is a dated receipt. Change a fixture payload, use Settings or **Check served files**, and confirm that a byte mismatch gates controls. Repeat in several tabs to inspect visibility behavior. These are manual checks to run against a newly built local candidate; automated fixtures do not qualify a live owner/model, physical audio or browser rendering.


## Paging, storage and disclosure checks

Use an isolated fixture workspace to exercise these behaviors before a separately authorized operator activation:

- Open a discovery-only and a mixed run/discovery swarm in History; continue past the first collection page. Open a child and a nested collection. Change the root during paging and verify the 409 recovery returns to the first page. Missing children remain explicit; displayed counts describe only known/current-page evidence.
- While another SQLite connection holds a writer reservation, read transport actions and recent operational receipts. Polling must complete without reserving the writer, creating storage, or migrating a read-only store.
- Inject a failure between Eval WAV and metadata publication. Inspect `/api/owner/benchmark/storage`, preview repair, then repair the exact selection. Retry and verify the same asset identity, one shared WAV, current grants, and unchanged originals. A preview must not write an intent or any bytes.
- Run the report/snapshot/restore CLI in [storage recovery](storage-recovery.md) against generated stores, including committed WAL state. Verify restored identities and the explicit non-atomic cross-store limitation. Restore stays staged and never replays owner work.
- Revoke or make routing authority unavailable between route construction and sending. Private evidence must be withheld; Monitoring keeps only safe operational status. A too-large streamed JSON response must fail before a private prefix is sent.

Automated fixture and package checks do not establish real-browser visual/accessibility, live model, physical audio, operator deployment, or whole-workspace backup coverage.
