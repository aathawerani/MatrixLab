# Repository structure

| | |
|---|---|
| **Owner** | the architects |
| **Status** | Approved |
| **Classification** | Internal |
| **Last reviewed** | 2027-01-01 |

How every product's repository is laid out, so that a person or a coding assistant finds the
same thing in the same place in every product. A new repository starts with this structure
already in it; `AGENTS.md` in the repository says the same in short.

## 1. One repository for one product

A product is one repository: what it must do (specifications), why it is built the way it is
(decision records), and the code of every module. A change to a rule, the code that follows
it and its tests travel in one merge request and are approved or taken back together. Each
customer's copy is one fork of that one repository.

A product with several parts is still one repository. Its parts are folders.

## 2. The top of the repository

| Path | Holds | Who approves a change |
|---|---|---|
| `README.md` | What the product is, what the current release contains, where to start reading | a lead |
| `AGENTS.md` | The rules a coding assistant reads first. The platform's part is the same everywhere; the product adds its own at the end | a lead |
| `docs/specs/` | The specifications | the architects and the decision owner |
| `docs/adr/` | Decision records | the architects |
| `docs/fitness/` | Rules about how the code is put together, each checked by the build | the architects, with a decision record |
| `docs/architecture/` | Diagrams, written as text | the architects |
| `docs/decisions.md` | Open questions, numbered, each with a default | the product owner |
| `docs/support/` | What the support desk gets with every release | a lead |
| `<module>-<component>/` | One folder per module (section 3) | as for any code |
| `tests/acceptance/` | The acceptance tests of the specifications | the architects or the leads |
| `tests/architecture/` | The checks for `docs/fitness/` | the architects, with a decision record |
| `flags.yml` | Switches for code that is merged but not released | a lead |
| `CHANGELOG.md` | Release notes | a release manager |

Nothing else belongs at the top. Notes from a meeting or a conversation, plans and lists
waiting for approval are not kept in a repository: what was decided becomes a decision
record, what is open becomes an entry in `docs/decisions.md`.

## 3. Modules

Each module of the product has one folder, named `<module>-<component>`.

| Component | Is | Example |
|---|---|---|
| `backend` | a service | `settlement-backend` |
| `worker` | a background or scheduled process | `reconciliation-worker` |
| `web` | a web application | `backoffice-web` |
| `mobile` | a mobile application | `customer-mobile` |
| `adapter` | the connection to one outside system | `switch-adapter` |
| `shared` | a library other modules use | `ledger-shared` |
| `database` | a database several modules share; only then, and with a named owner | `reporting-database` |

Names are lower case with hyphens and say what the module is for. Names that could mean
anything (`core-backend`, `service-backend`, `common-shared`) are not used, and a word is
not shortened unless everybody in the trade shortens it.

A product with a mobile app, a back office and a core looks like this:

```
wallet/
  README.md  AGENTS.md  CHANGELOG.md  flags.yml
  docs/            specs/  adr/  fitness/  support/  decisions.md
  accounts-backend/
  payments-backend/
  notifications-worker/
  backoffice-web/
  customer-mobile/
  switch-adapter/
  tests/           acceptance/  architecture/
```

Inside every module folder:

| Path | Holds |
|---|---|
| `src/` | the module's code |
| `tests/` | its own unit tests |
| `db/changelog/` | the changes to the database it owns, if it owns one |
| `contract/` | what it publishes for others to rely on: its interface, its messages, its codes |

The list of modules is the module table in the product's root specification: each module,
its folder, its component and the folders it may depend on. It is written as a list the
pipeline can read, and a module is added by changing that table first.

## 4. The database

- Each module that stores data owns its schema and changes it only through its own
  `db/changelog/` folder, with Liquibase. Changes go forwards only: a released change is
  never edited, a mistake is corrected by a new change.
- No module changes another module's schema, and nothing is changed by hand.
- The product's **data model** is a root specification (`docs/specs/root/`). It says where
  data lives, who owns each schema, and for each table which features and rules it comes
  from. The changelogs implement it.

## 5. Tests

- **Acceptance tests** prove the specifications: `tests/acceptance/<feature>/`, one file per
  user story, one test per acceptance test, each named by its ID (`PAY-AT-0031`). They
  change only when the specification changes.
- **Architecture tests** hold the rules in `docs/fitness/`: one test per rule.
- **Unit tests** live with the module, in its `tests/` folder.

## 6. Decision records

One file per decision, `<PRODUCT>-ADR-<number>-<short-name>.md`, with its facts (ID, status,
date, decision owner, what it supersedes or narrows) and four sections: context, decision,
rejected, consequences. Every record a specification cites is in `docs/adr/`. A decision
taken over from an earlier design is written down as a short record of its own.

## 7. From specification to code

| Status | Means | Code |
|---|---|---|
| proposed | written, under review (a draft) | none |
| accepted | every review finding decided, merged by its decision owner (approved) | may be written |
| superseded, retired | replaced, or no longer wanted | removed or left as the replacing rule says |

Work that is proposed may be incomplete and may be merged; each merge request is told what
still stands between it and `accepted`. The pipeline refuses the change of status until
everything is in place: the decision records it cites, written and accepted; the fitness
functions it names; the root specifications accepted, with the module table and the data
model; a README, the platform's rules in `AGENTS.md` untouched, and nothing in `docs/` that
does not belong there. So accepted work is complete, and code is written only for accepted
work.

The build tool, the libraries and their versions are decided in a decision record and named
in `AGENTS.md`. Nobody, person or assistant, picks their own.

## 8. Versions and releases

A product has one version for all its modules, `MAJOR.MINOR.PATCH`. A release is a tag
(`v2.3.1`) on the whole repository, from a `release/` branch; a customer's build adds the
customer and a build number (`v2.3.1+bank-a.1`).

## 9. What a product may change in what it starts with

The product's own README, the "This product" part of `AGENTS.md`, its own entries in
`flags.yml` and in the protected paths. Not the platform's rules in `AGENTS.md`, not the
checks, not the pipeline.
