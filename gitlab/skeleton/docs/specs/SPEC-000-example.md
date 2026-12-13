---
id: SPEC-000
title: A debit without an answer is held, not retried
type: rule
status: draft
authority: product
origin: An example of the form. Delete this file when the first real specification is written.
owner: architects
scope: product
work_item: OP#0
---

# SPEC-000: Example specification

## What must be true
1. A debit that receives no answer from the partner within 30 seconds is held, not retried.
2. A held debit is released or reversed only by a reconciliation result.

## Within what bounds
Applies to debits to external partners. Internal transfers are not affected.

## How it is checked
`tests/acceptance/` holds one test per numbered statement above.

## Not decided yet
What a customer sees while a debit is held (see `docs/decisions.md`).
