# Feed Ingest

See README.md for setup and checks.

## Conventions

- Log through `structlog`. Bind the supplier ID to the logger at the start of each load.
- A feed row that fails validation is skipped and counted. It never stops the load.
- Run `uv run ruff check .` and `uv run pytest` before committing.
