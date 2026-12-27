# Ledger Sync

Copies settled transactions from the payments ledger into the reporting database.

## Setup

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

Run `uv sync` again after you switch branches. Branches can pin different dependencies.

## Usage

```bash
uv run ledger-sync --since 2026-01-01
```

## Tests

```bash
uv run pytest
```
