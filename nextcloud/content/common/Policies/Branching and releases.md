# Branching and releases

| | |
|---|---|
| **Owner** | the leads |
| **Status** | Approved |
| **Classification** | Internal |
| **Last reviewed** | 2027-01-01 |

**Policy.** Applies to everybody who changes code in a product or in a customer's copy of
one. It says why the branches are what they are. The steps, click by click, are in the
handbook's "GitLab manual"; where that manual tells you to do something, this page is the
reason. How a repository is laid out is the handbook's "Repository structure".

Most of it is not left to memory: GitLab refuses a push to a protected branch, and the
pipeline refuses a merge request that breaks these rules.

## 1. What this is built on

1. **The product comes first.** A product is developed in one place, its own repository. A
   customer runs a version of it; a customer does not own a code base.
2. **One source of truth.** Every customer's code starts from a released version of the
   product and differs from it only where that customer needs it to.
3. **Three things are kept apart**, because they move at different speeds: the product
   moving forward (`main`), a version standing still so that it can be trusted (a release
   line), and what one customer runs (that customer's branch).
4. **Customer work does not leak into the product.** What one customer needed is never
   merged into the product. If it is worth having for everybody, it is built again in the
   product, properly, as ordinary product work.
5. **An exception does not become the system.** It is stated, it has a reason and an end,
   and it is recorded. Nobody works around a rule quietly.

## 2. Branches in a product

| Branch | What it is | How it changes |
|---|---|---|
| `main` | The next version. Always in a state that could be released | Only by merge request, merged by a lead |
| `feature/WP-123-short-name` | New work on one work package. Short-lived: days, not weeks | Yours, until it is merged |
| `fix/WP-123-short-name` | The fix for one defect, made from the branch that has the defect | Yours, until it is merged |
| `chore/WP-123-short-name` | Build, tools, dependencies | Yours, until it is merged |
| `release/2.3` | One version line that customers run. After it is opened it takes fixes only, never a new feature | Only by merge request, merged by a lead or a release manager |

Why short-lived branches: the longer a branch lives apart, the more it differs from
everybody else's work, and the harder and riskier it is to bring back. Small changes merged
often are reviewed properly; large ones are waved through.

Why a release line takes no features: a bank tests and certifies a version. A version that
keeps changing can be neither tested nor trusted. A feature that is not ready when the line
is opened waits for the next one, or is merged switched off.

A branch, a merge request and a commit name the work package they serve (`WP-123` in the
branch, `OP#123` in the title), so that anybody, and any tool, can go from a line of code to
the reason for it.

## 3. Versions and releases

- A version is `MAJOR.MINOR.PATCH`. `2.3.0` is the first release of line 2.3; `2.3.1` is its
  first fix.
- A release is a tag on a release line (`v2.3.1`). A tag is never moved and never deleted: a
  released version stays exactly what was released.
- A release line is opened from `main`, by a lead or a release manager, when `main` is green.
- How many lines are supported at once is decided per product, from what customers'
  contracts require. A line outside that window is kept for history and gets a fix only as
  an exception, recorded in a decision record.

## 4. A customer's copy

Each customer has a copy of each product they run, in that customer's own group in GitLab.
Customer-specific work happens there.

It is a copy and not a branch in the product, for one reason: **access**. People who work
for one bank must be able to see that bank's code and nobody else's, and a bank's
customisations must not be visible to people working for another. Branches in one
repository cannot give that; a repository per customer can.

The copy does not change the first principle. It is not an independent code base:

- It receives the product's release lines, with their version tags, from the product. Those
  lines arrive as they are and nothing is ever merged into them there.
- Nothing flows back from it into the product.

| Branch in the copy | What it is |
|---|---|
| `release/2.3` | The product's line as received. Read only |
| `customer/2.3` | **Exactly what runs in this customer's production.** Nothing more |
| `patch/WP-123` | A fix being delivered to this customer |
| `change/WP-123-short-name` | A change only this customer gets |
| `upgrade/2.4` | The move to a new product version, being prepared |

**The customer branch tells the truth about production.** A change reaches `customer/2.3`
only after it is running in that customer's production, and then as exactly the commit that
was deployed. So when a bank reports a problem, the branch shows what they have, with no
guessing. A build delivered to a customer carries the customer and a build number:
`v2.3.1+bank-a.1`.

## 5. Fixing a defect

1. **Decide what kind it is first.** The code broke a rule (fix the code, add a test); no
   rule covered the case (write the rule, then the code); the rule itself was wrong (its
   owner decides, then specification and code); or a customer relies on something nobody
   specified (decide: specify it, or correct it with notice).
2. **A defect in the product is fixed in the product**, on the release line the customer
   runs, and released as a new patch version. It is never fixed only in one customer's copy:
   every other customer on that version has the same defect.
3. **Then it is delivered** to the customer, adapted to their customisations where it has
   to be, with the adaptation written down.
4. **Then it is carried to everywhere else it applies**: the other supported lines, `main`,
   and every other customer on an affected version. Each gets its own merge request. Where
   it does not apply, that is said, with the reason. The fix is not finished until every
   one of those is settled.
5. **When a product fix breaks a customer's customisation**, the product fix stays and the
   customisation is adjusted.
6. **A defect only in customer-specific code** is fixed in that customer's copy and goes
   nowhere else.
7. **An emergency takes the same path** in a different order: the customer is served first,
   the rest follows and is tracked. There is no way around the pipeline, in an emergency
   least of all.

## 6. Upgrading a customer

An upgrade starts from the clean new version of the product. Only the customisations the
customer still needs are applied to it again, on `upgrade/2.4`. It is not made by merging
the new version into the old customer branch: that carries every old workaround forward.
When the upgrade is live, `customer/2.4` is opened and `customer/2.3` is closed and kept for
history.

## 7. When a customer's feature is worth having in the product

It is not merged across. It is put on the product's roadmap, specified like any other
feature, and built in the product. The customer gets it with a later version and drops
their own.

## 8. Exceptions

A rule on this page is set aside only openly: the reason, who agreed, and when it ends are
written in a decision record. A fix for a version outside the support window, a customer
kept on an old line past its end, a branch that has to live long: each is such a record.

## 9. Who may do what

| Action | Who |
|---|---|
| Push to `main`, `release/*` or `customer/*` | Nobody. Everything arrives by merge request |
| Approve a merge request | Somebody other than its author. A coding assistant's approval does not count |
| Merge | A lead; for releases also a release manager. A developer does not merge |
| Open a release line, publish a version | A lead or a release manager |
| Move or delete a released tag | Nobody |

## 10. Where the steps are

| To | GitLab manual |
|---|---|
| Make a change from start to merge | section 3 |
| Fix a defect | section 6 |
| Release a product | section 9 |
| Deliver a fix or a customer's own change to a customer | section 10 |

The manual does not yet have the steps for an upgrade (section 6 above). Until it does, a
release manager leads each upgrade.
