# FF-000: Example fitness function

> An example of the form. Delete it with the merge request that adds the first real rule.

**Enforces:** ADR-000 · **Runs in:** `tests/architecture/`

## Rule
Code in `channels-backend/` does not call `ledger-backend/` directly; it goes through
`settlement-backend/`.

## Why
So that every posting passes the same checks (ADR-000).

## How it is checked
An architecture test fails the build when an import crosses that boundary.
