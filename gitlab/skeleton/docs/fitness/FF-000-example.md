# FF-000: Example fitness function

> An example of the form. Delete it when the first real rule is written.

**Enforces:** ADR-000 · **Runs in:** `tests/architecture/`

## Rule
Code in the `channels` module does not call the `ledger` module directly; it goes through
`settlement`.

## Why
So that every posting passes the same checks (ADR-000).

## How it is checked
An architecture test fails the build when an import crosses that boundary.
