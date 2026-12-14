# Specifications

One file per rule set, `SPEC-nnn-short-name.md`: what must be true, who decided it, and the
bounds it applies within. Code and tests are derived from these files, not the reverse.

## The form

Every specification starts with a block of facts between two `---` lines, followed by named
sections. `SPEC-000-example.md` shows it filled in.

| Fact | Meaning |
|---|---|
| `id` | `SPEC-nnn`, the same as in the file name |
| `title` | one line saying what the rule is about |
| `type` | `invariant` (must never be broken), `rule`, `feature` or `quality` |
| `status` | `draft`, `accepted`, `superseded` or `retired` |
| `authority` | where its force comes from: `regulation`, `scheme`, `contract`, `product` or `customer`. When two rules meet, the higher one in this order wins |
| `origin` | why the rule exists: the regulation, contract clause, incident or request behind it |
| `owner` | who decides when this rule meets another: a team, or one person's username |
| `scope` | `product` (every customer) or `customer` (one customer) |
| `work_item` | the work package it belongs to, `OP#<number>` |

Asked for by the kind of specification:

- An **invariant** names its test in `verified_by` (the file must exist) and has a section
  `## Violation consequence`.
- A specification that **replaces** another names it in `supersedes`. A newer rule overrides
  an older one only this way, never by being newer. The replaced one is set to `status:
  superseded` in the same merge request, so its owner approves the replacement.
- A specification that **adds to** another names it in `extends`. Both stay in force.
- A **customer's delta** lives in `customer/specs/deltas/DELTA-nnn-short-name.md` in the
  customer's repository. It names the `customer`, the `product_version` it is a delta to, and
  under `delta` what it `adds`, `changes` or `removes`. It does not restate the product.

Sections every specification has: `## What must be true` (numbered statements, so tests and
reviews can cite each one) and `## Within what bounds`.

Good to have, and reported as "not filled" until they are: `subject`, `bounds`, `depends_on`,
`value`, `cost_of_delay`, `evidence`, `review`.

## How specifications relate

- Two accepted specifications on the same `subject` are not a conflict: one may extend the
  other. If neither names the other (`extends`, `supersedes`, `depends_on`), the check asks
  which it is, in a note. Whether what they say contradicts is for their owners.
- A customer's delta may `change` a product rule only if that rule declares `bounds`, and may
  never change or remove an `invariant`. Otherwise the rule's owner is asked first.
- `extends` and `depends_on` point at rules in force (`draft` or `accepted`), and links never
  run in a circle.
- An invariant keeps its test: a merge request that deletes the file named in `verified_by`
  is refused, even if it does not touch the specification.

## What happens in a merge request

- The `spec-checks` job reads every specification the merge request adds or changes and lists
  by name what is missing or does not fit the other specifications. The merge request cannot
  merge until nothing is.
- The `approval-gate` job asks for the approval of the specification's `owner`, in addition
  to the architects team (`.gitlab/protected-paths.yml`). For a specification that already
  exists, the owner is the one named on the target branch.
