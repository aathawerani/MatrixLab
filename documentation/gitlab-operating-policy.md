# GitLab Operating Policy

| | |
|---|---|
| Status | **Draft 0.2, for review** |
| Applies to | Product development and customer delivery on a self-managed GitLab (Free edition) |
| Implemented by | `gitlab/opentofu/` driven by `gitlab/platform.example.yml`; `gitlab/configure.py` as an independent check |
| Related | SDLC policy (gates and testing), branching article, specification model, AI operations layer |

This policy defines how GitLab is organised and governed for a company that builds products and
delivers them, with customisations, to many customers who each run their own mix of products and
releases. Every rule in it is either **enforced by a tool** or **enforced by process**; section 15
says which. Rules that cannot be checked are kept to a minimum.

The examples use a fictional company and customers (`acme`, `bank-a`, `bank-b`).

### Implementation status

| Part of this policy | State |
|---|---|
| Structure, teams and access, instance settings, projects, customer forks, protected branches and tags, merge settings, labels, customer inventory, drift detection (sections 2, 4, 6.1, 8, 13) | **Implemented** in `gitlab/opentofu/`, with `gitlab/configure.py` as an independent check; being exercised on the local lab |
| Repository skeleton, merge request templates, `approval-gate`, work-item and merge-request-block checks, protected paths, allowed-paths check (sections 3.3, 4.4, 6.2, 7, 11) | **Implemented** in `gitlab/policy/` and `gitlab/skeleton/`; being exercised on the local lab |
| Specifications at the level of the rule, held to the roadmap: facts per file and per rule, work packages checked against the roadmap's index, relations between rules, customers' deltas, approval by the decision owners of what a change touches (sections 3.3, 7.2) | **Implemented** in `gitlab/policy/spec_check.py`, `gitlab/policy/policy_check.py`, `openproject/roadmap.py` and `gitlab/skeleton/docs/specs/`; simulated by `gitlab/simulate.py --only specs`. Passed on the lab on 14 Dec 2026 (S1 to S11). How a product is brought in step by step: `documentation/runbooks/roadmap-and-specifications.md`. Whether two rules contradict each other in what they say is left to their owners |
| Scenario simulations for access rules and merge request rules | **Implemented** in `gitlab/simulate.py`; being exercised on the local lab |
| Release flow: release lines and versions, carrying them into customer repositories, customer branches, patches, the generated inventory, and their simulation (sections 4, 5.1, 13) | **Implemented** in `gitlab/release.py` and `gitlab/simulate.py`; being exercised on the local lab |
| Upgrades and retiring a release line, customer-specific changes, propagation to other release lines and customers (sections 4.3, 5.1 step 3, 5.2) | Designed; rules in place, flow not simulated |
| Documents in Nextcloud from the same file; publishing each release's support pack and each delivery from the pipeline (sections 13, 14) | **Implemented** in `nextcloud/` and `gitlab/policy/publish_documents.py`; being exercised on the local lab |
| Scanners, backport automation, OpenProject and Mattermost integrations (sections 5, 12, 15) | Designed; not implemented |

---

## 1. Principles

1. **The product is the root.** Product code, specifications and decisions live in the product
   repository. Customer repositories hold only what is specific to that customer.
2. **A customer branch is production truth.** It contains exactly what runs in that customer's
   production, nothing more.
3. **Forward only.** Database changes are never rolled back. Code is corrected by new commits.
4. **Fix where the customer runs.** A defect is fixed on the release the customer runs, delivered to
   that customer, then propagated to every other relevant branch.
5. **Customer code never merges into the product.** Valuable customer features are generalised and
   re-implemented in the product through normal development.
6. **Guardrails are code.** Specifications, architecture rules and invariants are files in the
   repository, checked by the pipeline. Weakening a guardrail requires a recorded decision.
7. **People are managed once.** Access is granted to teams, never to individuals project by project.
8. **Agents are contributors, not approvers.** AI agents may write code; only people approve and merge.
9. **Every change is traceable by machine.** Branches, merge requests and commits carry the work
   item they serve, in a fixed format, so that planning, support and AI tools can connect them
   without guessing.

---

## 2. GitLab structure

```text
teams/                      membership only; no code
  developers                everyone who writes code
  leads                     may merge to protected branches and cut releases
  architects                approve architecture, specifications and guardrail changes
  security                  approve security-sensitive changes
  release-managers          create release and customer branches, tags
  agents                    bot accounts used by AI coding agents (see section 11)
                            (project managers and support are teams too, marked `gitlab: false`: they have no
                            account or group here, only in the documents, chat and project planning)
products/                   one repository per product
  payments
  wallet
customers/                  one subgroup per customer; Private, classified Confidential
  bank-a/
    payments                fork of products/payments
    wallet                  fork of products/wallet
    deployment              optional: environment settings, deployment scripts
  bank-b/
    payments
dev/                        sandbox: demos, proofs of concept; developers may create projects and push to them
platform/
  platform-config           the configuration and customer inventory that drive this setup
```

### 2.1 Access

Access is granted by inviting a **team group** into a group, never by adding individuals.

| Group | developers | leads | architects | security | release-managers | agents |
|---|---|---|---|---|---|---|
| `products/` | Developer | Maintainer | Developer | Developer | Maintainer | Developer |
| `customers/<customer>/` | Developer (only if assigned) | Maintainer | Developer | Developer | Maintainer | — |
| `dev/` | Developer, may create projects and push to their default branch (no force push) | Maintainer | — | — | — | Developer |
| `platform/` | — | — | — | — | — | — |

- A customer subgroup is visible only to its members. By default the `developers` team is invited
  to every customer; a customer whose contract requires isolation gets its own team
  (`teams/bank-a`) instead.
- Joining, leaving or changing role happens in `teams/` only.
- `platform/` is restricted to platform administrators. (It cannot be called `admin`: GitLab
  reserves that name, along with `api`, `groups`, `projects`, `users` and others.)

GitLab Free can restrict protected branches by **role** only (Developer or Maintainer), not to
named people or groups. "Who merges" in this policy therefore means the Maintainer role, which is
held only by leads and release managers.

### 2.2 Instance settings

- Public visibility is restricted; projects are Private or Internal.
- Sign-up is disabled; accounts are created by an administrator.
- Two-factor authentication is enforced for all users.
- New users cannot create personal projects or top-level groups.

---

## 3. Repositories

### 3.1 One repository per product

A product is one repository containing all of its parts. A release, a customer fork and a fix
each touch one repository.

A product may be split into several repositories only with an ADR, when a part is built and
released independently by a separate team. Such a product then keeps a **release manifest**
listing the version of each repository that makes up a product release.

### 3.2 Naming

- Lowercase, words separated by hyphens, no unexplained abbreviations, except the work-item ID.
- Product repository: the product name (`payments`).
- Each module of the product is one folder at the top of the repository, named
  `<module>-<component>` (`settlement-backend`, `backoffice-web`, `customer-mobile`). The
  component is one of `backend`, `worker`, `web`, `mobile`, `adapter`, `shared`, and
  `database` for a database several modules share. Names that could mean anything
  (`core-backend`, `service-backend`) are not used.
- The list of modules is the module table of the product's root specification: each module,
  its folder, and what it may depend on. A module is added by changing that table first.
- Customer subgroup: the customer's short name, the same as in the documentation system.

### 3.3 Product repository layout

```text
payments/
├── AGENTS.md                     rules every agent reads first (section 11)
├── README.md                     what the product is, the current release, where to start
├── settlement-backend/           one folder per module, <module>-<component>
│   ├── src/
│   ├── tests/                    the module's unit tests
│   ├── db/changelog/             Liquibase: the schema this module owns (section 9)
│   └── contract/                 what it publishes for others to rely on
├── backoffice-web/  customer-mobile/  switch-adapter/  ledger-shared/
├── docs/
│   ├── specs/                    root/ (boundary, module table, data model), one folder per epic
│   ├── adr/                      <PRODUCT>-ADR-nnn-short-name: why, and what was rejected
│   ├── fitness/                  FF-nnn: a rule about the code's structure, checked by the build
│   ├── architecture/             diagrams as code (Mermaid, C4)
│   ├── support/                  what the support desk gets with every release
│   └── decisions.md              open assumptions awaiting confirmation
├── tests/
│   ├── acceptance/               <feature>/<user story>: one test per acceptance test; protected
│   └── architecture/             one test per fitness function; protected
├── db/changelog/                 only for a database several modules share; usually empty
├── flags.yml                     feature flags with owner and removal date (section 10)
└── .gitlab/
    ├── merge_request_templates/
    └── protected-paths.yml       protected paths and who approves them (section 7)
```

Until 1 January 2027 this section grouped code by kind first (`backend/settlement`,
`web/portal`) with one `db/changelog/` and `tests/unit/` for the whole product. A module is
now one folder that holds everything of its own, so that a task, its allowed paths and its
owner name one place. The people's version of this section is the handbook page "Repository
structure"; the repository's own is `AGENTS.md`, "Where things live".

No working notes, plans or lists for approval are kept in a repository: a decision becomes a
record in `docs/adr/`, an open question an entry in `docs/decisions.md`.

Each customer fork adds:

```text
customer/
├── CUSTOMIZATIONS.md             every customer change, by merge request
├── specs/deltas/                 ADDED / MODIFIED / REMOVED relative to the product release
└── db/changelog/customer/        customer-only Liquibase changesets
```

---

## 4. Branches and tags

### 4.1 Product repository

| Branch | Created from | Purpose | Who merges |
|---|---|---|---|
| `main` | — | The future of the product; always releasable | Maintainers |
| `feature/WP-<id>-<name>` | `main` | New work; short-lived | — |
| `fix/WP-<id>-<name>` | the branch being fixed | Defect fix | — |
| `chore/WP-<id>-<name>` | `main` | Build, tooling, dependencies | — |
| `release/<major>.<minor>` | `main` | One supported version line; fixes only | Maintainers |

| Tag | On | Meaning |
|---|---|---|
| `v<major>.<minor>.<patch>` | `release/*` | A released product version |

- Versions follow `MAJOR.MINOR.PATCH`. A release branch is cut per minor version; every patch is a
  tag on it.
- Release branches are created only by Maintainers (leads and release managers), and only when
  `main` is green.
- Tags are protected: nobody moves or deletes a released version.

### 4.2 Customer fork

| Branch | Created from | Purpose | Who merges |
|---|---|---|---|
| `release/<major>.<minor>` | copied from the product | The product's release line as received; opened and updated only by the release tool or a release manager, never merged into | nobody |
| `customer/<major>.<minor>` | product tag `v<major>.<minor>.0` | **What is in production** at this customer | Maintainers, fast-forward only |
| `patch/WP-<id>` | `customer/<major>.<minor>` | A fix being delivered | — |
| `upgrade/<major>.<minor>` | product tag of the new version | An upgrade being prepared | — |
| `change/WP-<id>-<name>` | `customer/<major>.<minor>` | A customer-specific change | — |

| Tag | Meaning |
|---|---|
| `v<major>.<minor>.<patch>+<customer>.<n>` | Build `n` of that product version for that customer, as deployed |

A customer repository does not follow the product by itself. `gitlab/release.py sync` copies each
release line the customer has, with its version tags, from the product, and opens
`customer/<major>.<minor>` at the first version. (GitLab opens a protected branch only at a commit
that another protected branch already contains; the copied release line is that branch.)

### 4.3 Production-truth rule

A change reaches `customer/*` only after it is running in that customer's production:

1. Work happens on `patch/*`, `change/*` or `upgrade/*`, with the full customer pipeline.
2. That branch is deployed to the customer's test environment, then production.
3. After production is confirmed, the deployed commit is tagged and the branch is merged into
   `customer/*` **by fast-forward**, so the branch tip is exactly the deployed commit.
4. One delivery at a time per customer branch. A second delivery is rebased onto the first once
   the first is live.
5. A rejected deployment is never merged.
6. When an upgrade goes live, `customer/2.4` is opened at the product version and `upgrade/2.4`
   is merged into it by fast-forward; `customer/2.3` is retired: protected against all pushes
   and kept for history.

### 4.4 Work items

Every branch except `main`, `release/*`, `customer/*` and `upgrade/*` names the work package it
serves in the planning system (OpenProject), as `WP-<id>`:

- Merge request titles start with `OP#<id>`, the form the planning system's GitLab integration
  recognises, followed by a short description: `OP#42 Hold timed-out debits for reconciliation`.
- Commit messages reference `OP#<id>` where practical.
- An incident from the support system is first recorded as a work package; its fix uses that ID.
- The pipeline rejects a merge request whose branch or title lacks a work-item ID.

### 4.5 Support window

The number of supported release lines is a setting (`supported_releases`), driven by customer
contracts. A release line outside the window stays in history as tags and read-only branches; it
receives fixes only by exception, recorded in an ADR.

---

## 5. Fix flow

### 5.1 Product defect reported by a customer

Example: `bank-a` runs `payments` 2.3.

1. **Fix on the product release the customer runs:** `fix/WP-<id>-<name>` from `release/2.3`, merged by
   merge request; release `v2.3.5`.
2. **Deliver to the customer:** `patch/WP-<id>` from `customer/2.3` in `customers/bank-a/payments`.
   Bring in the product fix and adapt it to the customer's customisations if needed; record any
   adaptation in the merge request. Deploy; on confirmation tag `v2.3.5+bank-a.1` and merge
   (section 4.3).
3. **Propagate:** to every other supported `release/*` line and to `main`, and to every customer
   on an affected release, each through its own merge request. Where the fix does not apply, the
   merge request is closed as **not applicable** with the reason. The original merge request
   carries `backport::needed` until every target is resolved.

### 5.2 Customer-only defect

The defect exists only in customer-specific code: fixed on `patch/WP-<id>` in that customer's
fork, labelled `scope::customer-only`. Nothing is propagated.

### 5.3 Emergency fix

The same path, with the customer delivery (steps 1–2) first and propagation (step 3) tracked by
label afterwards. Emergency fixes pass the same pipeline; there is no bypass.

### 5.4 Classify before fixing

Every incident fix declares one production signal (label `signal::`):

| Signal | Meaning | What changes |
|---|---|---|
| `defect` | The code broke an existing rule | Code and a test; the specification does not change |
| `gap` | No rule covered the behaviour | A new specification, then code |
| `wrong-rule` | The rule itself was wrong, or its context moved | A decision by the rule's owner, then specification and code |
| `hidden-dependency` | A customer relies on unspecified behaviour | Decide: specify it, or correct it with notice |

A fix whose root cause is in the product is always a product fix (5.1), never only a customer patch.

---

## 6. Merge requests

### 6.1 Rules on protected branches

- No direct pushes to `main`, `release/*`, `customer/*`. All changes by merge request.
- **Fast-forward merge only**: the branch must be rebased on its target, so what was tested is what
  is merged.
- Pipelines must succeed.
- All discussion threads must be resolved.
- At least one approval from someone other than the author (section 7).
- Source branches are deleted after merge.

### 6.2 Templates

| Template | Used for | Records |
|---|---|---|
| Feature | new work on `main` | linked specs, change risk, database impact, architecture impact, AI context, release note |
| Fix | defect on any product branch | signal, regression test, backport targets |
| Customer change | `change/*` in a fork | specification delta, why it cannot be configuration, owner |
| Patch | `patch/*` in a fork | product fix it carries, adaptation made, deployment evidence |
| Guardrail change | specs, ADRs, fitness functions, protected tests | the ADR that authorises it (section 7.2) |

Each template begins with a short machine-readable block, so that tools read the same facts a
reviewer reads:

```yaml
work_item: OP#42
type: fix
risk: medium
db: additive
specs: [SPEC-017]
signal: defect          # fixes only
backport_to: [release/2.2, main]
allowed_paths: [backend/settlement/**]   # optional: the change is then held to these paths
```

The pipeline validates the block against the labels and the changed paths.

Facts about a **rule** (authority, owner, scope, bounds) live in the specification. Facts about a
**change** (risk, database impact, release note) live in the merge request, which links to the
specification IDs.

### 6.3 Reverts

A merged change may be reverted on `main` with a lead's approval **only if it contains no database
change**. Database changes are corrected forward.

---

## 7. Approvals and protected paths

### 7.1 Approval gate

Specifications are written for roadmap items and at the level of the rule. The roadmap is
loaded into OpenProject first (`openproject/roadmap.py`), which writes an index of every item's
work package number into the product (`docs/specs/work-items.yaml`). A feature specification
and each of its user stories then name their work package, and the `spec-checks` job holds
them to the index: the number must be that item's, and a user story must belong to the feature
that specifies it. A number alone is not enough.

Two rules can be compared only when they use the same word for the same thing. Each product
keeps a glossary (`docs/specs/glossary.yaml`): one meaning for each term, and the words to avoid
for it. A change to it is approved like a specification. The pipeline refuses a faulty glossary
and notes, without refusing, a rule that uses a word to avoid.

Before a rule is proposed it is challenged by two reviewers who do not see each other's
findings, one looking for what it leaves open and one for what cannot hold. What they found,
and what the rule's decision owner decided on each finding, is kept beside the specification.
Where the platform asks for it (`policy.review_record`), a merge request that adds or changes a
rule cannot merge without that record. The pipeline checks that the record is complete; whether
the review was good is the owner's judgement.

Whether two rules contradict each other in what they say is not something a check can decide.
A local model is asked, and its answer is advice (`spec-review`): it lists the pairs of related
rules that may contradict, with its reason, in the job's log, and the job ends with a warning.
It never stops a merge request, it is not asked while `spec-checks` still has something
missing, and a model that is switched off or does not answer is reported and holds nothing
up. The model runs inside the environment and nothing is sent outside it. Its address and name
are settings (`policy.review_model`).

Every rule and invariant has an ID of its own and carries its authority, origin, decision
owner, scope and what proves it. The same job lists by name what a file or a rule is missing,
and holds rules to each other: a rule is replaced only by naming it under `supersedes`, and the
replaced rule is marked superseded in the same merge request; what a rule depends on is in
force; every acceptance test a rule names is defined; a customer's delta modifies only a rule
that says what may vary, and never an invariant. Whether two rules contradict each other in
what they say is not decided by a rule: that is for their owners. The form is in
`docs/specs/README.md` of every product.

`approval-gate` then asks for the file's decision owner and for the owner of every rule the
change adds, alters or removes. For what already exists the owner is the one named before the
change, so a merge request cannot hand a rule to a friendlier owner and approve itself.

GitLab Free does not enforce approvals. A pipeline job, `approval-gate`, enforces them instead:
it fails unless the merge request is approved by a person who is not its author and not a bot,
and by the owners of any protected path it touches. With "pipelines must succeed", a merge request
cannot merge without the approvals. The job is re-run after approval.

**One named exception.** A team can be too small for this: one person is the only architect and
also writes the specifications. The platform file can then name that person and the paths it
applies to (`policy.own_approval`). Their approval of their own merge request counts, for the
basic approval and for the protected paths and specifications they own, only while the merge
request changes nothing outside those paths; one file elsewhere and the ordinary rule is back.
The job says in its log that the exception was used. Nobody has it unless the file names them,
an agent can never have it, and the entry is removed when a second reviewer joins.

### 7.2 Protected paths

Defined in `.gitlab/protected-paths.yml` and read by `approval-gate` (GitLab's own CODEOWNERS
feature is part of the paid tiers, so this file uses its own name to avoid confusion):

| Paths | Approval from | Why |
|---|---|---|
| `docs/specs/**`, `specs/deltas/**` | the rule's decision owner, or architects | A specification change is a decision |
| `docs/adr/**`, `docs/architecture/**` | architects | Architecture memory |
| `docs/fitness/**`, `tests/architecture/**` | architects **and** a matching ADR change in the same merge request | A guardrail is relaxed only with a recorded reason |
| `tests/acceptance/**` | the owner of the specification the test verifies | Tests are never changed to make code pass |
| `db/changelog/**` | leads | Forward-only schema evolution |
| security-sensitive paths (authentication, cryptography, payments) | security | Security review |
| `.gitlab-ci.yml`, `.gitlab/**` | leads | The pipeline is the governance |

### 7.3 Architecture as definition of done

A merge request that changes structure (a new dependency, a crossed boundary, a new external
integration) must update the architecture description or an ADR in the same merge request. The
pipeline flags such changes; the reviewer confirms.

---

## 8. Labels

| Group | Values |
|---|---|
| `type::` | feature, fix, hotfix, tech-debt, customer-change |
| `risk::` | low, medium, high |
| `db::` | none, additive, transformational, destructive |
| `signal::` | defect, gap, wrong-rule, hidden-dependency |
| `scope::` | product, customer-only |
| `backport::` | needed, done, not-applicable |
| `customer::` | one per customer |

On GitLab Free the `group::value` form is a naming convention; GitLab's enforcement of one value
per group (scoped labels) is a paid feature, so the pipeline checks it instead.

---

## 9. Database changes

- Liquibase, for every product and customer, on every supported database.
- A module that stores data owns its schema and changes it only in its own
  `<module>-<component>/db/changelog/`. No module changes another's schema. The top-level
  `db/changelog/` is for a database several modules share, whose owner the root specification names.
- The data model is a root specification; the changelogs implement it.
- Changesets are incremental, never edited once applied, and forward only.
- Product changesets are never modified in a customer fork.
- Customer changesets live in `db/changelog/customer/`, prefixed with the customer, and carry a
  Liquibase context for that customer.
- Customer changesets may not alter product tables incompatibly; that is a product change.
- The customer pipeline tests an upgrade from the customer's current database version.

---

## 10. Feature flags and variation

- A feature that is not finished by the release cut is merged switched off. This is the only way
  to exclude a merged feature from a release.
- Every flag is declared in `flags.yml` with an owner, the specification it relates to, and a
  removal date. The pipeline reports expired flags.
- Variation nobody uses is removed, not left callable.

---

## 11. AI coding agents

- Agents work through **bot accounts** in `teams/agents`, with the Developer role: they can push
  feature branches and open merge requests, but never push to protected branches, approve or merge.
- Agent tokens are project-scoped, expire, and are never shared with people.
- Every product repository has an `AGENTS.md`: stack, module boundaries, where specifications and
  ADRs are, and what "done" means.
- A task given to an agent names the specification, the ADRs to follow, and the paths it may change.
  The merge request records the allowed paths; the pipeline compares them with the paths changed.
- Agents log assumptions in `docs/decisions.md`. Load-bearing assumptions must be confirmed by the
  responsible person before the merge request is approved.
- A failing protected test is a defect in the change, never in the test (section 7.2).
- A merge request does not say whether an agent or an assistant wrote it. Nearly all code is
  written with one, so the answer told nobody anything: every change passes the same checks.
  What stays different is the account: an agent's account never approves or merges.

### 11.1 AI services that read GitLab

AI services that analyse GitLab (code review, pipeline analysis, sprint and release insight,
incident triage) are distinct from coding agents:

- They use read-only service accounts with the Reporter role, scoped to the groups they serve.
- They respect GitLab visibility: content from a customer subgroup is used only for members of that
  customer's team.
- Content classified Confidential (all of `customers/`) is processed only by models running inside
  the company's environment, unless it is first sanitised.
- Their output is a recommendation with evidence (sources, rules applied, confidence), posted as a
  comment or stored for a person to accept, edit or reject. They never approve, merge or change
  settings.
- Deterministic rules produce the facts; the AI explains them.

---

## 12. Integrations

All integrations are configured as code (section 15), with secrets held outside the repository.

| System | Integration | Purpose |
|---|---|---|
| Planning (OpenProject) | Its GitLab integration, linking `OP#<id>` references | Merge requests and pipelines visible on the work package |
| Chat (Mattermost) | Mattermost notifications per group or project | Merge request, comment and pipeline events in team channels |
| Documentation (Nextcloud) | Pipeline jobs publishing over WebDAV | Release notes, evidence, inventory reports (section 14) |
| Support (helpdesk) | Work package created per incident | Incident ID becomes the work-item ID of its fix |
| AI operations layer | Project webhooks for push, merge request, pipeline and tag events, signed with a secret | Event history for analysis (section 11.1) |

Project webhooks are used because group webhooks are a paid feature; the configuration applies
them to every project from one definition.

---

## 13. Customer inventory

The single source of truth for which customer runs which product and release is a file in
`platform/platform-config`:

```yaml
products:
  payments: { supported_releases: ["2.2", "2.3", "2.4"] }
customers:
  bank-a:
    payments: { "2.3": active }
    wallet:   { "1.8": active, "1.9": upgrading }
```

It drives the GitLab configuration (forks, customer branches, protections), backport targets, and
reports. Release states: `active`, `upgrading`, `retired`. A retired branch is locked, never deleted.

Two generated pages make it readable without opening branches and tags. `gitlab/release.py`
writes them from the file and from what GitLab holds, so they cannot drift from either:

- `INVENTORY.md` in `platform/platform-config`: every product with its released versions, and
  every customer with the release line, its state, the exact version in production
  (`2.3.5+bank-a.1`) and whether a newer product fix is available.
- `INSTALLED.md` in a customer's `deployment` repository, where that customer has one (it is
  optional, `deployment: true`): the same, for that customer.

The same tool writes the version into each customer repository's description, makes
`customer/<line>` the branch that repository opens on, and lists each tagged build under its
Releases page, so opening a customer's product answers "what do they run" by itself.

"In production" is read from where `customer/<line>` points, which is why the deployed build is
tagged (section 4.3).

---

## 14. Evidence and documentation

- The repository holds what is checked: specifications, ADRs, fitness functions, tests, diagrams
  as code.
- The documentation system (Nextcloud) holds what people read and sign: release notes, compliance
  evidence, customer documents, incident reviews.
- At each release, the pipeline exports release notes (from merge request labels and titles) and
  scan summaries to the documentation system. Customer documents reference product documents and
  never copy them.

---

## 15. Enforcement on GitLab Free

| Control | How it is enforced | Strength |
|---|---|---|
| No direct pushes to protected branches | Protected branches | Tool |
| Only Maintainers (leads, release managers) merge and create releases and customer branches | Protected branches and tags | Tool |
| What was tested is what merges | Fast-forward merge setting | Tool |
| Pipeline and threads before merge | Project merge settings | Tool |
| Approval by a non-author person; owners of protected paths | `approval-gate` job (section 7) | Tool, via pipeline |
| Guardrail changes carry an ADR | `approval-gate` path rules | Tool, via pipeline |
| Settings are not changed by hand | Configuration as code; scheduled drift check | Tool, detective |
| Security, secrets, dependencies | Open-source scanners failing the pipeline | Tool |
| Agent stayed within allowed paths | Pipeline comparison | Tool |
| Work-item ID on every branch and merge request | Pipeline check | Tool |
| Merge request facts match labels and changed paths | Pipeline validation of the machine-readable block | Tool |
| Signal classification, backport completion | Required labels; open `backport::needed` report | Tool and process |
| Production-truth rule | Fast-forward-only `customer/*`, merged by Maintainers after deployment | Tool and process |
| Load-bearing assumptions confirmed | Merge request checklist | Process |

GitLab Premium (per-user subscription) replaces `approval-gate` with native approval rules and code
owners and adds audit events. Adopt it when an auditor or a customer contract requires native
enforcement, or when maintaining the workarounds costs more than the licence.

---

## 16. Changing this policy

Changes to this policy are made by merge request to the repository that holds it, approved by the
leads and architects. Deviations for a single case are recorded as an ADR in the affected repository.
