# Ledger Sync

See README.md for setup, usage and how to run the tests.

## Conventions

- Amounts are integer cents. Convert to dollars only when writing a report.
- Every query against the ledger is read-only. Writes go to the reporting database.
- Run `uv run pytest` before committing.
