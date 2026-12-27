# Checkout Service

See README.md for setup and tests.

## Conventions

- Every Paylane call goes through a client in `src/paylane/`. Do not call the API from route handlers.
- Amounts are integer cents in the currency's minor unit.
- Never log a card number, a CVC or a full Paylane token.
