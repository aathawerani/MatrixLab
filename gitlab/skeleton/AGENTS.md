# Rules for coding agents

Read this file first, every time.

Everything above "This product" is the platform's text and is the same in every product. It
is never edited in a product; what a product has to say goes under "This product".

## Before changing anything
1. Read the specification named in the task (`docs/specs/`) and the ADRs it lists (`docs/adr/`).
2. Change only the paths the task allows. When the task names them, list them in the merge
   request as `allowed_paths`; the pipeline compares them with what you changed.
3. If something is not specified, do not guess silently: add the assumption to
   `docs/decisions.md` and mention it in the merge request.
4. Use the product's words. `docs/specs/glossary.yaml` gives each term one meaning and lists
   the words to avoid for it: use the term, in specifications, code and messages alike. A
   word you need that is not there is proposed as a new entry, not quietly introduced.
5. Write code only for a specification whose status is `accepted`. A `proposed` one is still
   being decided: work on the specification, not on code for it.

## Never
- Never change a test under `tests/acceptance/` or `tests/architecture/` to make it pass.
  A failing protected test is a defect in the change.
- Never change `docs/specs/`, `docs/adr/`, `docs/fitness/`, `.gitlab/` or `.gitlab-ci.yml`
  unless the task says so explicitly.
- Never push to `main`, `release/*` or `customer/*`. Work on `<kind>/WP-<id>-<short-name>`
  and open a merge request titled `OP#<id> <description>`.
- Never choose a tool, a library or a version yourself. They are decided in a decision
  record and named under "This product".
- Never put a conversation's working notes, plans or lists for approval into the repository.
  A decision goes into `docs/adr/`, an open question into `docs/decisions.md`.

## Where things live
One repository holds the whole product: what it must do, how it is built, and the code.

| Path | Holds |
|---|---|
| `README.md` | What the product is, what the current release contains, where to start reading |
| `docs/specs/` | The specifications: `root/` for the whole product (its boundary, its structure and module table, its data model), one folder per epic, one file per feature. Also the files the platform generates and nobody edits: `work-items.yaml` |
| `docs/adr/` | Decision records, one per decision, and `SUPERSEDED.md` |
| `docs/fitness/` | One file per rule that only a check of the code's structure can hold |
| `docs/architecture/` | Diagrams, written as text |
| `docs/decisions.md` | Open questions, numbered, each with the default that applies until it is settled |
| `docs/support/` | What goes to the support desk with every release |
| `<module>-<component>/` | One folder for each module of the product (below) |
| `tests/acceptance/` | The acceptance tests of the specifications: a folder per feature, a file per user story, one test per acceptance test, named by its ID |
| `tests/architecture/` | The executable form of each file in `docs/fitness/` |
| `flags.yml` | Switches for code that is merged but not yet released. Not for settings a customer may change: those are specified in the features |
| `CHANGELOG.md`, `.gitlab/`, `.gitlab-ci.yml` | The release notes, the merge request rules, the product's own pipeline |

**A module's folder** is named `<module>-<component>`: lower case, words joined by hyphens, a
name that says what it is for (`settlement-backend`, not `core-backend` or `service-backend`).
The component is one of:

| Component | Is |
|---|---|
| `backend` | a service |
| `worker` | a background or scheduled process |
| `web` | a web application |
| `mobile` | a mobile application |
| `adapter` | the connection to one outside system |
| `shared` | a library that other modules use |
| `database` | a database several modules share, with its owner named in the root specification; only then |

Inside every module folder:

| Path | Holds |
|---|---|
| `src/` | its code |
| `tests/` | its own unit tests |
| `db/changelog/` | the changes to the database this module owns (Liquibase, forward-only), if it owns one |
| `contract/` | what it publishes for others to rely on: the interface, the messages, the codes |

The root specification's module table is the list of modules: each one's folder, what it is
and what it may depend on. A folder that is not in that table does not belong in the
repository; to add a module, change the table first.

## Done means
- The merge request block is filled in and true.
- Build, tests and policy checks pass.
- Specifications, ADRs or diagrams are updated when behaviour or structure changed.

## This product
<!--
Keep it short and current. It holds, and points instead of copying:
- what the product is, in two sentences, and which release is being built;
- the build tool, and the exact commands to build and to test;
- where the versions of tools and libraries are recorded (one file at the root), and the
  decision record that chose them;
- the root specification that has the module table;
- rules of this product that go beyond the ones above.
-->
