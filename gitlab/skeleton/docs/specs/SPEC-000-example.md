# SPEC-000: Example specification

> An example of the form. Delete it when the first real specification is written.

**Status:** example · **Owner:** the product's architect · **Work item:** OP#0

## What must be true
1. A debit that receives no answer from the partner within 30 seconds is held, not retried.
2. A held debit is released or reversed only by a reconciliation result.

## Within what bounds
Applies to debits to external partners. Internal transfers are not affected.

## How it is checked
`tests/acceptance/` holds one test per numbered statement above.

## Not decided yet
What a customer sees while a debit is held (see `docs/decisions.md`).
