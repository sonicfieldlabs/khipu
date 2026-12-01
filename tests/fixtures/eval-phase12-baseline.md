# Frozen Phase 12 replay evidence

`eval-phase12-dataset.json.gz` and `eval-phase12-study.json.gz` were generated on
2026-09-28 from commit `52a1d8e`, before Phase 13 application edits. That commit
contains the Phase 12 implementation and Phase 13 audit/plan. The accompanying
JSON manifest records both gzip and uncompressed hashes and the original study
comparison, including its policy identity and estimates.

The generator uses temporary workspaces, generated PCM, a two-arm Sound Matter
conformance study, one synthetic reference and two generated reviews per arm.
Scores are software assertions, not listening judgments or model rankings.

Generator invocation from the baseline checkout:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:tests python tests/fixtures/generate_eval_phase12_baseline.py
```

The checked-in generator has only been formatted since generation. It refuses to
overwrite the archives. Do not regenerate fixtures on later implementation code:
that would discard the historical compatibility evidence. Timestamps/workspace
provenance make fresh generation nondeterministic; regression tests verify the
retained bytes and replay the retained comparison exactly. Existing
`eval-v1-package.json.gz` continues to cover the historical built-in evaluator.
