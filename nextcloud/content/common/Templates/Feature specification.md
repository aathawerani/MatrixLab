# Template: feature specification

Copy the block below into `docs/specs/<EPIC>/<FEATURE>.md` of the product's repository and
replace everything in angle brackets. The roadmap item must exist first: its work package
numbers are in `docs/specs/work-items.yaml`. How to fill it in is in the handbook, under
"Writing specifications".

````markdown
---
id: <PRODUCT>-F-<epic>.<number>
title: "<what the feature does, in one line>"
type: feature
partOf: <PRODUCT>-EP-<epic>
release: "<release>"
priority: <Must | Should | Could>
status: proposed
decisionOwner: <team or username; unassigned until somebody is named>
work_item: OP#<the feature's work package>
---

# <ID>: <title>

## Purpose

<Two or three sentences: what it gives, to whom.>

## User stories and acceptance tests

### <PRODUCT>-US-<epic>.<feature>.<number> (OP#<the story's work package>)

As a <role>, I want <something>, so that <benefit>.

**<PRODUCT>-AT-<number>**

- GIVEN <a starting situation, with concrete values>
- WHEN <something happens, with concrete values>
- THEN <one thing that must be observed>

<One test for the allowed case, one for the refused case, one at each limit.>

## Rules

```yaml
rules:
  - id: <PRODUCT>-FR-<number>
    statement: "<Who> MUST <do what>. <Who> MUST NOT <do what>."
    status: proposed
    partOf: <this feature's ID>
    authority: <regulation | scheme | contract | product-invariant | product-default | customer>
    origin: [<regulation clause, decision record or agreement>]
    decisionOwner: <team or username>
    scope: product
    validatedBy: [<the acceptance tests above that prove it>]
```

## Out of scope

<What this feature deliberately does not do.>

## What a change for this feature may touch

<Components and paths.>
````
