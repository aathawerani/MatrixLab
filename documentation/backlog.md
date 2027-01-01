# What is still to be built

The list of what was decided but not built yet, kept so that nothing agreed on the way is lost
by the time its turn comes. Each item says what exists today, so that the later piece replaces
a manual step and does not reinvent it. Newest decisions are added here when they are made.

Last brought up to date: 29 December 2026.

Built since this list was started, and so no longer on it: roles and status rules in OpenProject,
stories and features placed by their ID, the compulsory fields in the same place on every form
(`openproject/README.md`). Proven on the lab on 16 December 2026: `openproject/simulate.py`, 30 of 30.

Built on 22 December 2026 (item 5 of the list below, as it was): **a local model compares rule
statements.** The `spec-review` job of the central pipeline, advice only
(`gitlab/policy/spec_review.py`, `gitlab/README.md`); the model server as an application of the
environment (`ollama`); the model's address and name as `policy.review_model`. Measured on the lab:
`qwen3.5:4b` got 20 of 22 pairs with a known answer right, missed no contradiction, raised 2 false
alarms, at 23 seconds a pair on 4 processors; `phi4-mini` missed 2 contradictions. The simulation
proves it with scenarios S12 to S14 (`gitlab/simulate.py --only specs`).

## 1. Planned next, in this order

| # | What | State today |
|---|---|---|
| 4 | **Bugs created from failing acceptance tests.** A test named after an acceptance test of a specification fails on the main branch: one bug appears under the user story that owns that test, and is reused while it stays open | Not built. The specification format already ties every acceptance test to a story |
| 6 | **The same gates for all code**, whoever or whatever wrote it: a change names a task's work package and its specification, stays inside the paths the task allows, and does not edit a protected acceptance test to make it pass | Merge request rules exist (`documentation/gitlab-operating-policy.md`); since 21 December 2026 they no longer ask whether a change was AI-assisted: the `ai_assisted` line and the `ai::` labels are gone, and `allowed_paths` holds any merge request that lists it. Still to build: the task's specification named and checked, protected acceptance tests. Agreed on 28 December 2026: code may implement only rules whose status is `accepted`; a rule that is still `proposed` holds the merge request |
| 7 | **Static analysis and secret scanning (SAST), then dependency scanning and a component list (SCA)**, before any deployment work | Not built |
| 8 | **Architecture rules that fail the build** | Not built |
| 9 | Packaging, deployment to test machines, dynamic testing (DAST) | Not started; no deployment machines yet |

Agreed on 28 December 2026 and not built, after reading PDD Kit (Proof-Driven Development Kit, a
research prototype from Microsoft Research and GitHub Next, MIT licence,
`github.com/githubnext/pdd-kit` at commit `b5f39dd`). What MatrixLab takes from it, what it
already had, and what does not fit:

| What | Decided | Where it comes from |
|---|---|---|
| **A glossary for each product**: every term with its meaning and the words to avoid for it. Read by people, by whichever model drafts a specification and by the `spec-review` job; a rule that uses an avoided word is found by a text search, without a model | **Built on 28 December 2026** (`docs/specs/glossary.yaml`, `gitlab/README.md`): the check of the glossary itself is a gate; a word to avoid in a rule is a note, to become a gate once a product's list has settled; existing specifications are judged only when changed. The simulation tests it with S17 to S20 (`gitlab/simulate.py --only specs`). **Still to build, the second step:** a rule names what it is about in glossary terms, so that rules about the same thing in different features are paired for the model's review; this changes the form of a rule. Measured on 28 December 2026 with `qwen3.5:4b` on the 22 pairs: 20 right and 2 false alarms without the glossary, 21 right and 1 false alarm with four terms defined, no contradiction missed either way. The alarm that stayed (a transfer refused above one limit, approved above a lower one) is the model's reasoning, not its vocabulary; a larger model is the thing to try. How a glossary is written: `documentation/runbooks/product-glossary.md` | The shared language of a domain is from domain-driven design (Evans). The list of words to avoid, written for agents as well as people, is PDD Kit's |
| **Only accepted rules are implemented** | Part of item 6 above | MatrixLab's own statuses; PDD Kit's "ready to prove" asks the same question |
| **A review record for a specification.** Before a rule is proposed, two reviewers that do not see each other's findings challenge it: one for what is unclear, missing or undefined, one for contradictions and for behaviour that meets the words and defeats the intent. Every finding names a concrete situation. The reviews are done outside the pipeline (today by two different models, by hand); the reviewer fills in a fixed format, which is kept beside the specification, and the pipeline checks the format: two reviewers named, every finding decided by the rule's decision owner | **Built on 28 December 2026** as a gate that an environment switches on (`policy.review_record`; on for the lab, commented out in the starter file): `gitlab/README.md`, `documentation/runbooks/reviewing-a-specification.md` with the two briefs. The simulation tests it with S21 to S25. Reviewer names are free text, and two reviewers who both find nothing pass: the check proves that a record exists and is complete, not that the review was good. First used on real specifications on 28 December 2026 (nine files, 45 rules, 98 findings); from that the runbook gained a brief for whoever prepares the review and assembles the record, and a finding may now be about a specification as a whole. That first form (one packet for each specification and brief, one chat each) meant 404 chats for 202 specifications, and two agents asked ten questions before starting. On 29 December it became one pack for both reviewers and one step a review, with the questions answered in the runbook. A product's first specifications are reviewed whole, in one pack that a reviewer splits by epic among agents it starts. Measured on 29 December: a reviewer that starts agents answered two whole products in one step each (202 specifications, 2,113 findings); a chat model without agents reviewed one specification of each and listed the rest as not reviewed, which the brief then allowed. The brief now has such a reviewer work in rounds, the person typing "continue". Measured the same day: three prompts for two products. The same chat model returned 17 contradictions under the plain brief and 78 when told to inventory the pack first and check its own answer last; both steps are now in the briefs. Not measured: how many of those findings hold, beyond the 17 that were read against the rules. Seen there and not solved: a reviewer that answers with an essay; two reviews by one model under one name; no place in the record for how serious a finding is. Not covered: a customer's delta. Still to decide per environment: when to switch it on | The two reviewers and their separate briefs are PDD Kit's. Automating them in the pipeline waits for a model that can do it inside the environment (item G below needs the same token) |
| **Evidence labels on every rule, for each release**: Proven, Tested, Trusted (it rests on something nobody checks, such as a partner's behaviour), Not applicable, and a fifth of our own, No evidence yet, for an accepted rule whose test does not exist. Published with the release documents | After acceptance tests exist and report by their IDs. Kept apart from enforced, detected, trusted, which says how a rule about teams is upheld, not how well a claim is evidenced | The four labels are PDD Kit's; the fifth is a change of ours |
| **Formal proofs in the pipeline** | Not now. PDD Kit proves Lean, Rust, TypeScript, C, C# and Go; a payment rule here will be in Java, which it does not cover, and it is a prototype that installs itself into coding agents. Reopen when a payment-critical rule lives in TypeScript, when a proof tool for Java has been evaluated, or to model one protocol (a debit's states) in TLA+, which proves the model and not the code | PDD Kit, as related work |

Already in MatrixLab and not taken again: a specification is not loosened to make code pass
(`AGENTS.md`, protected paths, the decision owner's approval), and specifications, decisions and
architecture rules already have their own places (`docs/specs`, `docs/adr`, `docs/fitness`), so
no second tree of plans and research is added.

**For whoever rolls the local model out to a real environment.** Do not copy the lab's model.
Read the machine's free memory and processors first and recommend the largest model that fits,
then measure it there on the 22 pairs before it is trusted: `configuration/roles/ollama/README.md`,
"Choosing the model for an environment". Where the model's machine goes and when it may be
switched off: `documentation/cost-and-availability.md`.

### Checks the repository standard still needs

The structure every product's repository follows was settled on 1 January 2027 and is written
down in three places that say the same: `gitlab/skeleton/AGENTS.md` ("Where things live"), the
handbook page "Repository structure", and `documentation/gitlab-operating-policy.md`, section 3.
Built on 1 January 2027, in `spec_check.py`, so in the pipeline and with `--all` alike: checks
1, 2, 6 and 7, and the part of 4 that needs no code (the module table is a yaml block
`modules:` and its folders follow the naming; the data model is the root specification with
`holds: data-model`); also that a named fitness function exists, and that an invariant no
longer says "to be written with" a feature that is specified. They stop nothing while work is
`proposed`: the job lists them under "Before this can be accepted". A merge request that sets
a specification, a rule or a decision record to `accepted` is refused until they hold for it
and for what it rests on, and so is one that deletes a record or fitness function accepted
work rests on. Unit-tested and dry-run; scenarios S26 to S29 are written and not yet run on
the lab. Still to build: 3, 5, 8, 9, and for 4 that a top-level folder is a module of the
table (which is also what would catch a renamed module folder under accepted work). Not
decided: a product whose `AGENTS.md` was seeded from an earlier skeleton is told its
platform part differs every time the platform's text changes, and must copy it by a merge
request of its own.

The list as it was written:

1. **A cited decision record exists.** A rule's `origin` that names a record of the product
   fails when `docs/adr/` has no such record; another product's record as `origin` fails.
2. **The platform's part of `AGENTS.md` is the platform's.** Everything above "This product"
   equals the skeleton's text; the check fails when it differs.
3. **Code only for an accepted specification.** A merge request that changes a module names
   its specification, and fails while that specification, or a record it rests on, is
   `proposed`. (Part of item 6 above.)
4. **A module's folder is in the module table**, and is named `<module>-<component>`.
5. **Acceptance tests and specifications agree**: every acceptance test ID in a
   specification has exactly one test under `tests/acceptance/`, and the reverse.
6. **No example file beside a real one; no stray document** at the top of `docs/`.
7. **A decision record has its facts and its four sections**, "Rejected" among them.
8. **The index of settings is generated** from the rules' `variesBy`, into the product's own
   repository, like `work-items.yaml`. The tool lives here; no product's settings do.
9. **The data model and the changelogs agree**: a table or column the changelogs produce
   that the data model does not have fails the build.

Also undecided: a skeleton file cannot be added to a product that already exists (its main
branch is closed to pushes), and a changed skeleton file does not reach one either. So an
existing product is brought to a new standard by its own merge requests, and a project
README cannot be seeded; the standard says what it holds, and somebody writes it.

### Decided and not built: a baseline for the roadmap, and an agent that works unattended

- **Baseline of the roadmap's dates (discussed 29 December 2026).** OpenProject's own Baseline compares
  with yesterday only in the Community edition, and stores no named baseline in any edition. Chosen
  direction: the dated roadmap file is the baseline; two date fields on each work package, filled once
  from it and not overwritten; a report of days late or early per epic and feature, as a command of
  `openproject/roadmap.py`. A second baseline is a new dated file beside the first, never an edit. Not
  chosen: a plugin, or changing OpenProject's code to open the Enterprise feature. A schedule for the
  report is a job for n8n later and needs nothing built now.
- **A coding agent that works while nobody is there (agreed 1 January 2027, to be built last).** It
  would take tasks marked ready for it, and may do one thing more than read: push its own branches and
  open merge requests, which pass the same gates and approvals as anybody's. Before it: the
  specification gate in use and the first epic's findings decided; the code gates (build, tests,
  scanners, code only for accepted rules); then a pilot of one repository, one weekend and a few tasks.
  Open: it runs on an API key with a spending limit, not a personal subscription; code leaves the
  company in bulk, which its owner has to agree to; review on Monday, not writing, is the limit.

## 2. What the automation tool (n8n) takes over

Each of these works today as a command somebody runs, or not at all. With n8n it happens by
itself, within seconds of the event, and nothing built so far has to change.

| # | Event | What happens | Today |
|---|---|---|---|
| A | A task or bug is created or its "Belongs to" changes | It is put under the user story it names. If the number is no user story of that product, a comment on the item tells its maker, and whoever keeps the board is told in chat | `openproject/roadmap.py link`, run by hand; the wrong ones are listed in its output |
| B | An epic, feature or user story is created, renamed, moved or given a release | The roadmap's index is written again from OpenProject and proposed to the product's repository as a merge request (`docs/specs/work-items.yaml`) | `openproject/roadmap.py index`, run by hand, and a merge request made by hand |
| C | An epic, feature or user story is created by somebody who is not a product owner or scrum master, or with an ID used twice, or under the wrong kind of parent | The product owner is told, with who made it | Reported by `roadmap.py index` when it is run |
| D | A specification's merge request is merged | The feature and its user stories move to "Specified" | By hand |
| E | A task's merge request is merged | The task moves to "Developed" | By hand |
| F | All acceptance tests of a user story pass and its merge requests are merged | The story is proposed as done to the product owner (the definition of done, computed) | Not built |
| G | The local model finds a possible contradiction between rules (item 5 above) | A comment on the merge request, and the rules' decision owners are told in chat | Not built; needs a token that may comment, which the pipeline deliberately does not have |
| H | An acceptance test fails on the main branch (item 4 above) | A bug under the story that owns the test | Not built |
| I | A scanner reports a finding (item 7 above) | A bug under the feature of the component | Not built |
| J | A support ticket is handed to the developers | A bug in the product, under a user story chosen by the lead | The support desk's button creates a task in the customer's project (lab only) |

## 3. Decisions still open

- **A form of our own for creating roadmap items, tasks and bugs.** OpenProject cannot check a
  number against other work packages while it is typed, cannot limit a type to a role, and
  cannot make a parent compulsory. A small form in front of it could: it would offer only the
  types the person's role may create, let them pick the user story from a list instead of
  typing a number, and give a new item the next free ID. Creating would then be taken away
  from everybody in OpenProject itself, which is a lock OpenProject does have, and everything
  else (boards, status, comments, time) would stay in OpenProject. The natural place for such
  a form is the automation tool or the chat system, both of which know who is asking. Against
  it: one more thing to run, and OpenProject's own quick ways of adding an item stop working.
  To be decided when the automation tool is in place.
- **A wrong but real story number** in "Belongs to" cannot be detected by any rule; only a
  person reviewing the story sees it. A pick-list (previous point) makes it less likely.
- **The compulsory fields sit under "Other"** on every form, because that is where OpenProject
  itself puts a new field on a form left as it came, and a form of that kind did not keep a
  different place when the tool gave it one. The top of "Details" would be easier to find.
- **A person who renames themselves in another tool.** The chat tool finds them by their
  email (built 21 December 2026). The other three tools find people by username only.
  Whether a person can rename themselves there, and what a run then does, has not been
  checked: GitLab lets people change their username unless that is switched off. To be looked
  at before it happens, not after.
- **Documents already in Nextcloud go stale when the repository's text changes.** Since
  21 December 2026 a run lists them and `--replace "<document>"` takes the repository's text
  for the ones named. Still by hand: somebody has to read the list and decide. An edit made
  in Nextcloud and a change in the repository to the same document cannot be merged; the
  repository is where these documents are changed.
- **The GitLab manual has no steps for upgrading a customer.** The policy "Branching and
  releases" states the rule (start from the clean new version on `upgrade/<line>`, reapply
  only what is still needed, then open `customer/<new line>` and close the old one), and
  says that a release manager leads each upgrade until the manual has the steps. A test
  ties the two: when the manual gains them, that sentence has to go.
- **The policy page and the tool must say the same.** `Policies/Planning and tracking work.md`
  in the documents is what people read about OpenProject: the two compulsory fields, who may
  do what, which role gives which status. A test holds its status table to the roles in
  `openproject/configure.py`; the sentences around it are kept by hand. Whoever changes a
  role, a status or a field changes the page in the same commit. Policies for GitLab (merge
  rules) and for specifications are not written as policy pages yet: the handbook has them
  as manuals.
- **A testers team**, or developers testing for now. The Tester role is defined and no team
  has it yet.
- **A developer cannot assign a task to themselves or correct its text**, because that needs
  the right to edit any work package, the roadmap included. A scrum master or lead does it.
  Decided 22 December 2026: it stays so until the automation tool is there. With it: taking
  a task into work assigns it to whoever did, and a correction to one's own task is a
  request the tool carries out.
- **Leads keep OpenProject's Project admin role** until there is a product owner; then they
  become Lead-like members and the product owner holds the roadmap.
- **Work package numbers in specifications written outside the environment.** Whoever writes a Since 29 December 2026 the writing model is told to leave the numbers out, check its work with `spec_check.py --all --roadmap` (numbers not asked for), and fill them in from the index when it is brought back (`documentation/runbooks/starting-a-products-specifications.md`); that is still a hand-carried step, and `stamp` would remove it.
  specification elsewhere cannot know the numbers, so every epic, feature and story heading
  fails `spec-checks` until they are filled in from the index (457 such lines for two products on
  28 December 2026, filled by a private script). Two ways, neither built: a command next to
  `index` that fills them in, with a preview; or the check takes the number from the index by
  the item's ID and the files stop carrying it, which also keeps a specification the same in
  every environment (the numbers differ between installations, the IDs do not). Not urgent
  while the script exists; decide when it is in the way.
- **A repository that exists is never brought up to a newer skeleton.** The tool seeds a
  repository once, before `main` is closed to pushes. A file added to `gitlab/skeleton/` later
  cannot be created in a product that exists: the apply fails with "not allowed to push into
  this branch" (seen on the lab on 28 December 2026, when the glossary was first put in the
  skeleton and then taken out again). Until the tool can open a merge request, the skeleton
  gets no new files. After every change to `gitlab/skeleton/`, existing products are updated by
  hand through a merge request (`gitlab/README.md`). Nothing lists which products are behind.
- **The guide that travels with a roadmap file** is written outside this repository. It must
  say what the runbook says: load in place, never empty a project first
  (`documentation/runbooks/roadmap-and-specifications.md`, "Loading into a project that already
  holds a roadmap").
- **A `product-owners` team** in the platform file, so that rules about business and
  regulation name a role as decision owner and not a person. No longer optional: the specifications
  loaded on the real environment on 28 December 2026 name `product-owners` as decision owner,
  and `spec-checks` refuses an owner that is no team of the platform file. The starter file
  has no such team yet.
- **The checklist "Ready for implementation"** (Handbook, "Writing specifications") is
  guidance. Some points could become checks: a default on every setting, one observation per
  acceptance test.
- **Statements in a fixed sentence shape** (WHEN ..., THE ... MUST ...), so that "same
  situation, different obligation" can be searched for without a model.
- **Which machines run at every hour and which only while people work**, to lower the cost of a
  real environment: the reasoning, the rules that keep a stopped machine harmless, and what to ask
  the holder of the cloud account are written down (`documentation/cost-and-availability.md`).
  Nothing is automated, and only the lab has been measured. To decide per company: Nextcloud and
  OpenProject at night; whether GitLab must run at night.
- **A single-machine lab on a cloud account** (for teaching, or to try the platform without a
  Hyper-V host), created for a test and deleted by hand afterwards. Not built: the lab is
  described for Hyper-V only and the cloud stacks have never created a machine. An estimate of
  the cost is in `documentation/cost-and-availability.md`, section 6. No automatic deletion is
  wanted in the scripts.
- **The model's review, further.** It compares every rule of a changed file, not only the rules
  that changed; comparing against the target branch would ask fewer questions. The model server
  has no sign-in and relies on the private network. Larger models have not been measured.
- **Service restarts after automatic updates, on the real environment.** Ubuntu restarts
  every service that uses a library an automatic update replaced, at the moment the update
  runs. The lab holds those restarts since 28 December 2026 (`hold_service_restarts`). The
  real environment does not set it, so its GitLab and databases can be restarted that way at
  any hour. Setting it there needs the other half as well: an agreed time when services are
  restarted, or the updates are installed and never used.
- **Docker's address ranges on the real environment.** The lab names its own
  (`docker_network`, 23 December 2026) because an office network used Docker's default
  addresses and no pipeline job could resolve a name. The real environment's machines keep
  Docker's defaults. Naming ranges there restarts Docker and every application on each
  machine, so it is done only if its network turns out to use `172.17.0.0/16` and the
  networks after it, and then in an agreed window.
- **The support desk and its email** run on the lab only. On the real environment they wait
  for more machines; email then needs a real shared mailbox.

## 4. Where the proof of what is built is kept

`README.md` (status tables), `documentation/gitlab-operating-policy.md` (rule by rule), and
`documentation/runbooks/roadmap-and-specifications.md` (bringing a product in, step by step).
