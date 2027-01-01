# Specifications

These files are the source of truth for what the product must do. Code, tests and work
packages link to them; they are never copied elsewhere. Code and tests are derived from these
files, not the reverse.

## The roadmap comes first

A specification is written for a roadmap item. The roadmap lives in OpenProject, where every
epic, feature and user story has a work package number. `work-items.yaml` in this folder is
that roadmap as a list (written by `openproject/roadmap.py index` in the platform's
repository): for each item its number, type, parent and the file its specification belongs
in. Nobody edits it by hand; it is written again when the roadmap has changed.

Two kinds of name, each with one job:

- **IDs** (`PAY-F-01.02`, `PAY-FR-0012`) are the same in every installation. Tests, commits
  and other specifications use them.
- **Work package numbers** (`OP#52`) are for tracking and differ from one OpenProject to the
  next. A feature specification, each of its user stories, a branch and a merge request carry
  one. Rules and invariants carry none: they are not work, they are what stays true.

## Three levels

| File | Holds |
|---|---|
| `root/<PRODUCT>-ROOT-nn-<name>.md` | what holds for the whole product: its boundary, its structure with the **module table**, its **data model** and the **invariants** |
| `<EPIC>/README.md` | a module of the product: its value, the conditions for that value, its features. An epic never closes; releases are tracked by version |
| `<EPIC>/<FEATURE>.md` | one feature: its **user stories** with their **acceptance tests**, and its **rules** |

A root specification outranks every feature specification. A feature that contradicts a root
is a defect in the feature.

## Identifiers

| Item | Form | Where |
|---|---|---|
| Epic | `PAY-EP-01` | `PAY-EP-01/README.md` |
| Feature | `PAY-F-01.02` | `PAY-EP-01/PAY-F-01.02.md` |
| User story | `PAY-US-01.02.01` | a `###` section of the feature |
| Rule | `PAY-FR-0012` | the `rules` block of a feature |
| Invariant | `PAY-INV-003` | the `invariants` block of a root specification |
| Acceptance test | `PAY-AT-0031` | named in the feature, implemented in `tests/acceptance/` |
| Decision record | `PAY-ADR-...` | `docs/adr/` |
| Fitness rule | `PAY-GR-07` | `docs/fitness/`, implemented in `tests/architecture/` |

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

## Facts on a file

`id`, `title`, `type` (`root`, `epic`, `feature`), `status` and `decisionOwner` on every file.
A feature adds `partOf` (its epic) and `release`. An epic and a feature add `work_item`.

## Facts on a rule

| Fact | Meaning |
|---|---|
| `id`, `statement` | The rule. Statements say MUST, MUST NOT or MAY; a statement with none of them obliges nobody and is refused |
| `status` | `proposed` until its decision owner approves it, then `accepted`. A replaced rule becomes `superseded`; one that simply ends, `retired`. Rules are marked, never deleted |
| `partOf` | The feature the rule belongs to |
| `authority` | `regulation`, `scheme`, `contract`, `product-invariant`, `product-default` or `customer`. This is precedence, in that order: when two rules meet in one transaction, the higher wins |
| `origin` | Why the rule exists: a regulation clause, a decision record, an agreement |
| `decisionOwner` | Who may resolve a conflict or approve a change: a team or a username. `unassigned` only while the rule is `proposed` |
| `scope` | `product`, or something narrower such as a channel |
| `validatedBy` | The acceptance tests, invariants or fitness rules that prove it |
| `supersedes` | A rule this one replaces. A later rule wins only through this link, and the replaced rule is marked `superseded` in the same merge request |
| `dependsOn` | Rules or invariants this rule relies on; they must be in force |
| `conflictsWith` | A known conflict: what with (`id`), how it was resolved (`resolution`) and by whom (`decidedBy`) |
| `variesBy` | The `setting` a customer may vary and its `bounds`. A rule without it does not vary |
| `implementedBy` | The components that implement it |

An invariant carries `id`, `statement`, `authority`, `origin` and `validatedBy`.

Priority (what is built first) is not on the rule: it is the feature's release and its Must,
Should or Could. Priority never decides which rule wins.

## Ready for implementation

A feature is ready when somebody who has never seen the product could write its tests from
the file alone. In short: every rule has a test for the allowed case, the refused case and
each limit; every exception in a rule has its own test; every test names concrete values and
one result; every setting has a type, unit, bounds and default; every identity, time limit
and failure has a stated behaviour; messages name their fields and codes; rules an auditor
would ask about name their evidence; and a section says what is left out. The full checklist,
with the question behind each point, is in the documents system: Handbook, "Writing
specifications". The specification does not repeat the roadmap, another specification, or the
text of an open point.

## A customer's differences

A customer's differences are deltas in that customer's repository, under
`customer/specs/deltas/<PRODUCT>-DELTA-nn-<name>.md`. A delta names the `customer`, the product
`release` it is a delta to, and under `delta` the rules it `modifies`, `removes` or `adds`. It
may modify a rule only inside that rule's `variesBy` bounds. It may not touch an invariant, nor
remove a rule whose authority is `regulation` or `product-invariant`.

## The glossary

`docs/specs/glossary.yaml` holds the product's words: for each term its one meaning, the words
to avoid for it, and related terms. A product starts without the file; the first merge request
that needs a term adds it, in this form:

```yaml
terms:
  - term: held debit
    means: A debit that got no answer from the partner in time and waits for reconciliation.
    avoid: [pending debit, stuck debit]
    see: [reconciliation]
```

Two rules can be compared only when they use the same word for the same thing. So write rules
in the glossary's terms, and add a term before a rule needs it. A change to the glossary is
approved like a specification. The pipeline refuses a glossary in which a term is defined
twice or has no meaning, a word is both a term and a word to avoid, a word is to be avoided
for two different terms, or `see` names a term that is not there.

A rule that uses a word to avoid is not refused: it gets a note naming the term. A word search
cannot tell "client" the customer from "client certificate", so a person reads the note.

## The review record

Before a rule is proposed, two reviewers challenge it, without seeing each other's findings:
one looks for **gaps** (what the rule leaves open), one for **contradictions** (what it says
that cannot hold). Every finding names a rule and one concrete situation. The rule's decision
owner then decides each finding: the specification is `changed` because of it (the rule, its
test, a setting, the text around it), or the finding is `dismissed`, with a note. All of it is kept beside the specification, in a file of the same name ending in
`.review.yaml`:

```yaml
reviews:
  - date: 2026-12-29
    covers: [PAY-FR-0001]
    reviewers:
      - by: claude
        brief: gaps
        findings:
          - rule: PAY-FR-0001
            situation: The partner answers one second after the time limit.
            decision: changed
            decidedBy: ari
            note: The rule now says a late answer is ignored.
      - by: chatgpt
        brief: contradictions
        findings: []
```

A finding about the specification as a whole, which no single rule answers, names the
specification's own ID under `rule`.

A correction that alters no meaning needs no reviewers: an entry with `date`, `covers`,
`kind: wording` and a `note`.

Where the company has switched it on, a merge request that adds or changes a rule (its
statement, or what a customer may vary) is refused until an entry added in the same merge
request covers that rule and is complete. Rules nobody touched need nothing.

## What the root specifications always hold

Whatever else a product puts in `root/`, two things are always there, because code cannot be
laid out or stored without them.

**The module table**, in the root specification of the product's structure, as a yaml block
like the invariants, so that the pipeline can read it. One entry per module: its name, its
folder, its component, and the folders it may depend on.

```yaml
modules:
  - name: Settlement
    folder: settlement-backend/
    component: backend
    dependsOn: [ledger-shared/]
  - name: Ledger
    folder: ledger-shared/
    component: shared
    dependsOn: []
  - name: Back office
    folder: backoffice-web/
    component: web
    dependsOn: [settlement-backend/]       # its published contract
```

One root specification has the table. No two modules share a folder, `dependsOn` names
folders of the table, and following it never leads back to where it started.

A folder is named `<module>-<component>`, the component being one of `backend`, `worker`,
`web`, `mobile`, `adapter`, `shared`, `database` (`AGENTS.md`, "Where things live"). The
table is the list of modules: code goes nowhere else, and a new module is a change to this
table first.

**The data model**, as a root specification of its own (`PAY-ROOT-04-data-model.md`), with
the same facts as any other and one more, `holds: data-model`, by which the pipeline knows it. It says where each kind of data lives, which module owns each
schema, and for every table which features and rules it comes from. It is the specification
of the database; the `db/changelog/` folders of the modules are its implementation.

## What does not belong in this folder, or beside it

- **Anything generated is generated by the platform**, never written or corrected by hand,
  and says so in its first line. Today that is `work-items.yaml`, from the roadmap. An index
  of the settings the rules allow (`variesBy`) is to be generated the same way; one produced
  by a script outside the repository will be wrong the first time a rule changes, so until
  the platform writes it, its first line says that the specifications are the authority and
  that it may be out of date.
- **No working notes.** A plan, a list waiting for approval or the record of a conversation
  is not a specification. What was decided goes into a decision record (`docs/adr/`); what
  is still open goes into `docs/decisions.md`.
- **No example files once there is a real one.** The merge request that adds the first real
  specification, decision record or fitness function deletes the example of that kind.
- **Other documents under `docs/`** are few and each has an owner: `decisions.md` (the
  product owner), `support/` (the leads), `guides/` for explanations that decide nothing.
  Something that states what the product must do belongs here, in a specification.

## From proposed to accepted

An author writes `proposed`; an author does not accept their own work. A specification
becomes `accepted` when its review record shows every finding decided, and its decision
owner merges the change of status. The same holds for a decision record. **Code is written
only for an accepted specification** that rests on accepted records.

Proposed work may be incomplete, and may be merged. The `spec-checks` job lists what still
stands in its way under "Before this can be accepted", and passes. **The change of status is
where it is enforced**: a merge request that sets a specification, a rule or a decision
record to `accepted` is refused, with "cannot be accepted yet" and the reason, until all of
this is in place:

- every decision record its rules cite is in `docs/adr/`, has its form, and is `accepted`;
- every fitness function it names is in `docs/fitness/`, and every invariant that proves
  one of its rules names its own proof (no "to be written");
- the root specifications are `accepted`, and among them are the module table and the data
  model;
- the repository is as `AGENTS.md` describes it: a `README.md` with the headings
  `## What it is`, `## This release` and `## Where to start`; the platform's part of
  `AGENTS.md` word for word, and "This product" filled in; `docs/decisions.md` and the
  glossary; no example file beside a real one; nothing at the top of `docs/` but
  `decisions.md`, `specs/`, `adr/`, `fitness/`, `architecture/`, `support/` and `guides/`;
- what the job asks of any specification, with the review record where the company asks
  for one.

Afterwards, a merge request that takes away what an accepted specification rests on (deletes
a record it cites, or its fitness function) is refused as well.

## Open points

`[NEEDS CLARIFICATION D-<number>: ...]` marks a point a decision owner must settle. The number
names the entry of `docs/decisions.md` that holds the default until it is settled.

## What happens in a merge request

- The `spec-checks` job reads every specification the merge request adds or changes and lists
  by name what is missing or does not fit: a fact on a file or on a rule, a work package that
  is not that item's, a user story that belongs to another feature, an acceptance test nobody
  defines, a rule replaced without being marked, a delta outside a rule's bounds. The merge
  request cannot merge until nothing is missing. Things only an owner can judge are notes.
- The same job lists, under "Before this can be accepted", what the work still rests on
  that is not there yet. That list stops nothing until something is set to `accepted`
  ("From proposed to accepted").
- A rule that uses a word the glossary says to avoid gets a note naming the term to use.
- The `spec-review` job then gives advice. A model that runs inside the company reads each
  rule you changed next to the rules it could meet and lists the pairs that may contradict,
  with its reason. It ends with a warning and cannot stop the merge request. A model can be
  wrong both ways: read the reason. Where it is right, change one of the rules, or record
  the conflict and how it was resolved under `conflictsWith`; a recorded pair is not asked
  about again.
- The `approval-gate` job asks for the approval of the architects team
  (`.gitlab/protected-paths.yml`), of the file's decision owner, and of the decision owner of
  every rule the change adds, alters or removes. For what already exists, the owner is the
  one named before the change.
- When a test derived from a specification fails, the code is wrong until the rule's owner
  says the rule must change. Protected tests are never edited to pass.
