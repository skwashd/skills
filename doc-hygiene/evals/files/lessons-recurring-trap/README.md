# Checkout Service

Takes card payments for the storefront through the Paylane API.

## Setup

```bash
npm ci
cp .env.example .env
```

## Tests

```bash
npm test
```

Integration tests run against the Paylane sandbox and need `PAYLANE_SANDBOX_KEY`.
