# Writing specifications

For product owners, project managers, leads, architects and anybody who asks an AI agent to
write or change a specification. The same rules are checked by GitLab on every merge request,
so a specification that does not follow them cannot be merged.

## The order of things

1. **Roadmap.** A product's roadmap (epics, features, user stories, tasks) is loaded into
   OpenProject. Every item gets a work package number.
2. **Specification.** A specification is written for a roadmap item, never before it. It
   names the work package of its feature and of each user story.
3. **Code.** A merge request names the work package of the task it does. Tests are named
   after the acceptance tests in the specification.

## Two kinds of name

| Name | Example | What it is for |
|---|---|---|
| ID | `PAY-F-01.02`, `PAY-FR-0012` | Says what a thing *is*. The same everywhere, for ever. Used in specifications, tests and commits |
| Work package number | `OP#52` | Tracks the *work*. Given by OpenProject. Used on a feature, a user story, a branch and a merge request |

Rules and invariants have an ID and no work package: they are not work, they are what stays true.

## What goes where

| Level | File in the product's repository | Holds |
|---|---|---|
| Product | `docs/specs/root/` | What holds for the whole product, and its **invariants**: what no configuration, customer or agent may change |
| Epic | `docs/specs/<EPIC>/README.md` | A module of the product: what it is worth, to whom, and under which conditions. An epic never closes; releases are tracked by version |
| Feature | `docs/specs/<EPIC>/<FEATURE>.md` | **User stories**, each with its **acceptance tests**, and the feature's **rules** |

## A feature specification

````markdown
---
id: PAY-F-01.01
title: "Hold a debit that gets no answer"
type: feature
partOf: PAY-EP-01
release: "1.0"
priority: Must
status: proposed
decisionOwner: architects
work_item: OP#52
---

# PAY-F-01.01: Hold a debit that gets no answer

## User stories and acceptance tests

### PAY-US-01.01.01 (OP#53)

As an operations officer, I want a debit without an answer to be held, so that money is never sent twice.

**PAY-AT-0001**

- GIVEN a debit sent to a partner
- WHEN no answer arrives within the time limit
- THEN the debit is held and is not sent again

## Rules

```yaml
rules:
  - id: PAY-FR-0001
    statement: "A debit that receives no answer from the partner within the time limit MUST be held. It MUST NOT be retried."
    status: proposed
    partOf: PAY-F-01.01
    authority: product-invariant
    origin: [PAY-ADR-003]
    decisionOwner: architects
    scope: product
    variesBy:
      setting: debit.answer_seconds
      bounds: "10 to 120"
    validatedBy: [PAY-AT-0001]
    implementedBy: [payments-service]
```
````

## Writing a rule

- **One rule, one obligation**, said with MUST, MUST NOT or MAY. A statement with none of the
  three describes and obliges nobody; it is refused.
- **Say who or what** must do it ("the payment service"), and give numbers their unit and
  their side ("within 30 seconds", "at most 3 attempts").
- **No words a test cannot fail**: fast, easy, simple, flexible, robust, appropriate, as needed.
- **Every rule says:**

| Fact | Question it answers |
|---|---|
| `authority` | Where does its force come from? `regulation`, `scheme`, `contract`, `product-invariant`, `product-default` or `customer`. When two rules meet, the higher in this order wins |
| `origin` | Why does it exist? The regulation clause, decision record or agreement behind it |
| `decisionOwner` | Who decides when it meets another rule, and who approves a change? A team or a person. `unassigned` only while the rule is `proposed` |
| `scope` | Does it hold for the whole product, or something narrower? |
| `validatedBy` | What proves it? The acceptance tests, invariants or fitness rules |
| `variesBy` | May a customer vary anything? Then: which `setting`, within which `bounds`. A rule without it does not vary |

- **A newer rule wins only by saying so.** It names the old rule under `supersedes`, and the
  old rule is marked `superseded` in the same merge request, so its owner sees the replacement.
  Rules are marked, never deleted.
- **A known conflict is written down**, under `conflictsWith`: what with, how it was resolved,
  who decided.

## Writing an acceptance test

Under its user story, with a name of its own and three lines:

```
**PAY-AT-0001**

- GIVEN a debit sent to a partner
- WHEN no answer arrives within the time limit
- THEN the debit is held and is not sent again
```

Every user story has at least one. Every rule names the tests that prove it.

## What is not decided yet

Write `[NEEDS CLARIFICATION D-07: the largest limit a customer may set]` at the place, and add
entry D-07 to `docs/decisions.md` with who can decide and the default that applies until they
do. Developers and agents work to the default and do not guess further.

## What a customer may have differently

A customer's differences are a *delta* in that customer's repository. It does not restate the
product. It lists, by ID, the rules it `modifies`, the rules it `removes` and what it `adds`.
It may modify a rule only inside that rule's `variesBy` bounds, may not touch an invariant, and
may not remove a rule whose authority is `regulation` or `product-invariant`. Anything else is
a question for the rule's owner, not a change in code.

## What GitLab checks, and who approves

| GitLab says | It means |
|---|---|
| `missing ...` | Something required is not there or does not fit. The merge request cannot merge |
| `note ...` | Worth a look by the owner. Does not block |
| `(not changed here, but this merge request breaks it)` | The change removed something another specification relies on |

A change to a specification is approved by an architect, by the decision owner of the file,
and by the decision owner of every rule the change adds, alters or removes, and never by its
own author alone.

What no rule can check is whether two rules contradict each other in what they say. That is
for their owners.
