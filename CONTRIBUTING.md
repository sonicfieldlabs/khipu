# Contributing to Khipu

Contributions are welcome when they make Khipu's listening evidence, privacy
boundaries, operator controls, or interface reliability stronger.

## Getting Started

1. Open an issue before a large contract, schema, or architecture change.
2. Fork the repository and create a focused branch.
3. Install dependencies:

   ```sh
   npm ci
   uv sync --locked
   ```

4. Add or update tests and public documentation alongside your change.
5. Run the verification suite from [README.md](README.md#verify-it) before
   opening a pull request.

Do not commit recordings, model weights, credentials, personal paths, tailnet
hostnames, or private listening history.

## Contracts to Preserve

- Every listening, refusal, and unresolved outcome stays attributable.
- Owner-only switches stay off `khipu-mcp` profiles; agents only reach tools the
  owner explicitly enables per workspace.
- Dated records, stored receipts, and legacy `telar/` or `centaur/` contract
  identifiers are never rewritten retroactively.
- `python3 scripts/check_private_source.py` and `python3 scripts/audit_dist.py`
  must pass with zero findings.
