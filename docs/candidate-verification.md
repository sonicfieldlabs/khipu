# Candidate verification

Run the existing consolidated workflow from the intended dirty or clean source:

```sh
uv run --locked python scripts/check_candidate.py --out /new/external/evidence
```

Use `--offline` when the locked npm and uv artifacts are already cached. Select
cache directories explicitly with `npm_config_cache` and `UV_CACHE_DIR` when
needed. The output must be new and outside the checkout. See the
[local package guide](local-packages.md) for bootstrap prerequisites.

The workflow copies the exact selected source bytes into a disposable Git
repository. Its local fixture commit and tag exercise release packaging; they
do not commit, tag or publish the operator checkout. Source, both frontend
trees, wheel and sdist are bound by the quality and release receipts. A failure
retains logs in a separate `-failed` evidence directory.

Tool configuration uses an explicit environment allowlist. Owner roots and
model caches are fresh fixture paths; inherited provider credentials, owner
URLs and interpreter injection are excluded. Python tests and replay admit
only sockets bound by their own fixture process. The default-root resolver test
owns its own XDG root. Dependency installation can use the registry unless
`--offline` is selected; it does not execute live owners or models. npm's install
advisory check is disabled, so advisory review stays a separate dated observation.

## Executed matrices

`verification-matrices.json` records all declared method/path operations, the
expected and passed pause/stop/stale denial cases, local-only ingress denial,
and named ingress, lifecycle, revision and final-disclosure regressions. It
also binds private read/recovery behaviors to actual frontend TAP passes.
Skipped, failed, missing or TODO evidence cannot satisfy a row. The registry
coverage regression compares the declarations with routes on the real app.

The stale-save regression additionally verifies that no owner write occurred.
Private-read rows cover expiry during stalled reads, withdrawal, hidden pages,
navigation, workspace generations, late replies, binary downloads, copied
dialogs, shared telemetry, Research and History paging recovery. These are
fixture software guarantees, not proof of a live owner deployment.

## Layers of evidence

| Layer | Evidence and limit |
| --- | --- |
| Source and integrated fixtures | Full suites, executed matrices, naming, inventory, CSS and source claims |
| Built and installed candidate | Both reader builds, distribution scan, exact package payloads, installed imports and save/reopen checks |
| Frozen evidence | Original resource hashes plus replay roundtrip; generated runtime provenance has its own identity |
| Dependencies and advisories | Exact lock/cohort, licenses, timestamped public advisory queries and explicit unknown/excluded entries |
| Browser | Exact served artifact identity, real navigation, keyboard/focus, contrast, narrow layouts, reduced motion, print and error recovery |
| Live owners and devices | Separate deployment, source, model and device selection and qualification |
| Scientific and public use | Separate rights, independent review, calibration, corpus and publication gates |

A successful local
quality workflow is not deployment, publication, physical audio or model-quality
qualification. Existing operator builds and environments require a separately
scoped activation; use the accepted artifact identity rather than assuming an
older running preview serves the current source.
