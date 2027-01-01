# GitLab configuration as code

Sets up a self-managed GitLab according to
[`documentation/gitlab-operating-policy.md`](../documentation/gitlab-operating-policy.md), from one
YAML file. `platform.example.yml` describes a fictional company; copy it and change it.

| Part | Role |
|---|---|
| `platform.starter.yml` | **Start here for a real GitLab**: the structure and rules with no products, customers or people |
| `opentofu/` | **Applies everything**: instance settings, teams, access, projects, forks, protected branches and tags, merge settings, labels, the policy pipeline, the repository skeleton |
| `policy/` | **The policy pipeline**: the checks every merge request must pass, and the pipeline that runs them |
| `skeleton/` | **What a new product repository starts with**: folders, merge request templates, protected paths, `AGENTS.md` |
| `configure.py` | **Independent check** of the same file, written separately against GitLab's API. Reports what OpenTofu cannot see, and creates customer branches from product tags |
| `release.py` | **Carries product releases into customer repositories** and publishes the inventory: who runs which version |
| `status.py` | **Shows what a GitLab looks like now**, read-only; saved before a first apply, it is the rollback record |
| `runner_check.py` | **Checks the runner** can pull the policy image, install PyYAML and reach GitLab, in a temporary project |
| `simulate.py` | **Lab only.** Acts as the example users and tries to break each rule |

## Apply the structure with OpenTofu

```bash
sudo bash gitlab/opentofu/run.sh plan  gitlab/platform.example.yml   # show, change nothing
sudo bash gitlab/opentofu/run.sh apply gitlab/platform.example.yml   # shows the plan, asks for "yes"
```

`run.sh` installs OpenTofu if it is missing, reads the administrator token from the file named
in the YAML (hence `sudo`; or set `GITLAB_TOKEN` yourself), and keeps the state file in
`/var/lib/matrix-platform`, outside the repository.

- **State.** OpenTofu remembers what it created in its state file. Keep that file; without it
  OpenTofu would try to create everything again. Back it up with the machine, never commit it.
- **Nothing is deleted by accident.** Groups, projects and users carry `prevent_destroy`:
  removing one from the YAML makes the plan fail. Memberships, shares, protection rules and
  labels are removed when they are removed from the file; that is how access is revoked.
- **Apply is patient.** It waits for GitLab to answer before it starts, and if GitLab stops
  answering partway (a 502 under load, a restart), it waits and continues from where it stopped,
  up to three times. Before continuing it adopts anything GitLab created without confirming
  it, which would otherwise fail the next attempt with "already taken".
- **Apply verifies itself.** After applying, `run.sh` plans again and repeats the apply if anything
  is still pending, and only then prints `Verified`. On a new GitLab the instance settings
  (sign-up off, project limits) take effect on the second pass; the lab found that.
- **Drift.** A setting changed by hand in GitLab shows up in the next `plan`.
- **Roles inside teams.** GitLab gives a member of an invited team the lower of two roles: their
  role inside the team, and the role the team was invited with. Members are therefore given the
  highest role their team is invited with (leads are Maintainers inside `teams/leads`). The lab
  simulation found this: with every member a Developer, no lead could merge.

## A real GitLab, and one already in use

Start from `platform.starter.yml`, not from the example: it has the same groups, teams, rules,
policy pipeline and labels, but no products, no customers, no accounts, two-factor required
and no simulation. Copy it somewhere private (it will hold real names), fill it in, and add
products, customers and people over time by editing it and applying again.

If the GitLab already has a top-level group with one of the names in the file (often the
sandbox), take it under management first, or the apply stops with "already taken":

```bash
sudo bash scripts/gitlab/create-admin-token.sh               # the tools' token, in a root-only file
sudo python3 gitlab/runner_check.py --config <your file>     # can the runner run the policy jobs?
sudo python3 gitlab/configure.py plan --config <your file>   # preview; needs nothing installed
sudo bash gitlab/opentofu/run.sh adopt <your file>           # existing groups; changes nothing in GitLab
sudo bash gitlab/opentofu/run.sh plan  <your file>           # read every line; expect "0 to destroy"
sudo bash gitlab/opentofu/run.sh apply <your file>
```

The full sequence, with the go/no-go checks, the backup and the rollback, is the runbook
`documentation/runbooks/gitlab-operating-policy-rollout.md`.

`adopt` covers every group and project the file names, and a skeleton file only when it is
exactly the one from this repository; a file somebody else wrote is never taken over.

What is inside an adopted group is left alone: projects the file does not name are never
changed. The plan shows any setting of the group itself that would change. Existing accounts
named as team members are used as they are; only accounts listed under `users` are created.
Take a GitLab backup before the first apply.

## The policy pipeline

GitLab Free does not enforce approvals or code owners, so a pipeline does it.

- OpenTofu creates the project `<admin group>/ci-policy` and writes `policy.gitlab-ci.yml` into
  it, generated from `policy/`. Every product and customer repository is set to use that file
  as its pipeline configuration, so a merge request cannot remove or weaken the policy jobs.
  The central file then includes the repository's own `.gitlab-ci.yml`.
- Three jobs run on every merge request:
  - `merge-request-checks`: work item in branch and title, the merge request block, labels that
    agree with it, changes staying within the paths their merge request allows, declared database changes, and an
    ADR accompanying any guardrail change.
  - `spec-checks`: every specification the merge request adds or changes is complete, rule by
    rule, fits the other rules, and names the roadmap items it is written for (the form is in
    `skeleton/docs/specs/README.md`); what is missing is listed by name in the job's log.
- Each product has a glossary, `docs/specs/glossary.yaml`: for every term its one meaning, the
  words to avoid for it, and related terms. A product starts without the file; it is added and changed
  through merge requests like a specification (it is not part of the skeleton: the tool cannot
  add a file to a repository whose `main` is already closed to pushes, and an apply would fail
  on every existing product). `spec-checks` refuses a faulty glossary (a term defined twice
  or without a meaning, a word that is both a term and to be avoided, a word to avoid that
  points at two terms). A rule that uses a word to avoid is not refused; it gets a note naming
  the term, because a word search cannot tell two uses of a word apart. The `spec-review` job
  gives the model the meaning of each term the two rules use. How a glossary is written, with a
  brief to hand to whoever writes it: `documentation/runbooks/product-glossary.md`.
- With `policy.review_record: true`, `spec-checks` also asks for a review record. A rule that a
  merge request adds or changes (its statement, or what a customer may vary) must be covered by
  an entry, added in the same merge request, of `<specification>.review.yaml`: two reviewers
  with different names, one with the brief `gaps` and one with `contradictions`, and on every
  finding a concrete situation and the decision of somebody who may decide for that rule (its
  owning team; an architect while it is `unassigned`). A change of wording only is recorded as
  `kind: wording` with a note. Rules nobody touched need no record, and an entry approved
  earlier is not judged again. The reviews themselves are done outside the pipeline; the job
  proves a record is there and complete, not that the review was good. The briefs for the two
  reviewers, and a brief for whoever prepares the review and puts the record together:
  `documentation/runbooks/reviewing-a-specification.md`.
- The same job holds a product to the repository standard (`gitlab/skeleton/AGENTS.md`, "Where things live"):
  cited decision records exist and have their form, named fitness functions exist, a root specification has
  the module table and one is the data model, README and `AGENTS.md` are in place, nothing stray lies in
  `docs/`. While work is `proposed` this is listed under "Before this can be accepted" and stops nothing; a
  merge request that sets something to `accepted` is refused until it holds.
- Outside a pipeline, `python3 gitlab/policy/spec_check.py --all <folder>` judges every specification of a
  folder as new, with no GitLab: for whoever writes specifications, before handing them over
  (`documentation/runbooks/starting-a-products-specifications.md`).
- One more job gives advice and can stop nothing. `spec-review` runs when a merge request
  changes a specification and `spec-checks` has nothing missing: a local model reads each
  changed rule next to the rules it could meet (the invariants, the rules of its feature, what
  it depends on, what varies by the same setting) and lists the pairs that may contradict,
  with its reason. The job then ends with a warning. A person decides: change a rule, or record
  the conflict and its resolution under `conflictsWith`. The model runs inside the environment
  (the `ollama` application); its address and name are `policy.review_model` in the platform
  file, and without them the job says that no model is configured. A model that does not
  answer is reported in the log and holds nothing up. How well a model does is measured, not
  assumed: `python3 gitlab/policy/spec_review.py --pairs tests/spec_review_pairs.yaml` asks it
  22 pairs with a known answer (`configuration/roles/ollama/README.md`).
  - `approval-gate`: approval by a person who is not the author and not an agent, and by a member
    of the owning team for each protected path (`.gitlab/protected-paths.yml`, read from the
    target branch). Run it again after approving. `policy.own_approval` in the platform file can
    name one person whose approval of their own merge request counts, for the paths it lists
    (operating policy, section 7). A repository that already exists is never brought up to a
    newer skeleton by the tool; whoever does that by hand changes `AGENTS.md` and
    `.gitlab/merge_request_templates/**` as well as `docs/**`, so a sole architect needs those
    paths listed too for that merge request.
- With "pipelines must succeed", a merge request cannot merge until both are green.
- Each repository gets a read-only project token (`MATRIX_GATE_TOKEN`) for the gate. It can read
  only its own project, and OpenTofu rotates it before it expires, so apply at least every few
  months.
- The team lists the gate uses are written into the generated file. After changing a team in the
  YAML, apply again.
- The jobs need the image named under `policy.image` and install PyYAML when they start, so the
  runner needs to reach Docker Hub and PyPI (or mirrors of them).

**The skeleton is seeded once**, before `main` is closed to direct pushes; customer forks are
created afterwards and so inherit it. Later changes to a product's files go through merge
requests in that product. On an instance where the products already exist with `main` closed,
add the skeleton through a merge request instead.

Limits worth knowing: the checks are as strong as a pipeline can make them. Whoever merges is
still a lead, sees the diff, and is the final control; a change to `.gitlab-ci.yml` or `.gitlab/`
needs a lead's approval for that reason.

## Releases and the inventory

Versions are `MAJOR.MINOR.PATCH`. A release manager releases a product in GitLab itself: create
`release/2.3` from `main` (**Code > Branches**), then publish `v2.3.0` on it (**Deploy >
Releases**). Each later fix on that line is published as `v2.3.1`, `v2.3.2`, and so on. The
product's Releases page is the list of its versions.

A customer repository does not follow the product by itself:

```bash
sudo python3 gitlab/release.py plan --config gitlab/platform.example.yml   # show, change nothing
sudo python3 gitlab/release.py sync --config gitlab/platform.example.yml
```

`sync` copies each release line a customer has, with its version tags, into that customer's
repository, opens `customer/2.3` at `v2.3.0` when the line is `active`, and rewrites two pages:

- `INVENTORY.md` in `<admin group>/platform-config`: products and their versions; customers with
  release line, state, exact version in production and whether a product fix is waiting.
- `INSTALLED.md` in a customer's `deployment` project, for customers that have one. That project
  is optional (`deployment: true` under the customer) and off by default; it is a home for
  environment settings and deployment scripts, not needed for seeing versions.

It also puts the version where it is seen first. Each customer repository's description reads
"In production at bank-a: 2.3.1+bank-a.1 (release line 2.3)", so the list under
`customers/bank-a` shows every product's version; the repository opens on `customer/2.3`, the
code that is in production; and each tagged build is listed under its **Deploy > Releases**.
Each product's description gives its latest version.

A fix then reaches a customer as a patch: branch `patch/WP-<id>` at the new product version,
merge request into `customer/2.3`, deploy, merge, and tag the deployed build
`v2.3.1+bank-a.1`. That tag is what the inventory reports as "in production".

Run `sync` after every product release, or on a schedule.

## Publishing a release to the documents system

Each product has a `docs/support/` folder: the services, their logs, what to collect for each
kind of problem, known issues. It is written for people outside the development team, it is a
protected path, and it is the only part of a repository that is ever copied out of GitLab.

When a version tag is created, the job `publish-documents` in the central pipeline writes to
Nextcloud (`policy/publish_documents.py`):

| Tag | Where | What |
|---|---|---|
| `v2.3.1` in a product | `Products/<product>/v2.3/2.3.1/` | `Support/` (the support pack), `CHANGELOG.md`, `Published.md` |
| `v2.3.1+bank-a.1` in a customer repository | `Customers/bank-a/Deliverables/<product>-2.3.1+bank-a.1/` | `Delivery.md`: what, when, by whom, which pipeline |

Every version keeps its own folder; nothing is replaced or deleted. A product version that
merely arrives in a customer repository publishes nothing.

Setting it up: `documents.publish` in the platform file names the address, the account and a
token file. `nextcloud/configure.py apply` creates the account, lets it write only under
`Products` and each customer's `Deliverables`, and keeps its app password in that root-only
file. `gitlab/opentofu` then gives it to the `products` and `customers` groups as protected
variables. Version tags are protected, so only a release pipeline can read them; a merge request
pipeline never can. Apply Nextcloud first, then GitLab. Where the two run on different
machines, copy the token file to the same path on the GitLab server.

Humans read the result in Nextcloud. It is also the reviewed, access-controlled source from
which a search index for a support assistant can later be built; the assistant never needs
access to GitLab.

## Prove it (lab only)

```bash
sudo python3 gitlab/simulate.py --config gitlab/platform.example.yml
```

Acts as the example developer, lead, architect and agent, and tries each rule: direct pushes,
tags, isolated customers, merge requests with a missing work item, wrong labels, a guardrail
change without an ADR, an agent outside its paths, merging without approval, self-approval,
approval by an agent, and a protected path approved by the wrong team. It then plays one release
line end to end: the product is released, reaches a customer, a defect is fixed and released, the
patch is delivered and tagged, the inventory shows it, and the support pack and the delivery
record appear in Nextcloud. Prints PASS or FAIL per scenario. It writes test data and runs only when the YAML says `simulation: {enabled: true}`.

## Check it independently

```bash
sudo python3 gitlab/configure.py plan --config gitlab/platform.example.yml
```

After `tofu apply` this should report nothing to change. If it does report a difference, the
two implementations disagree about what the file means, and one of them has a fault.

It additionally:

- warns about members, shared groups and protection rules that exist in GitLab but not in the
  file (OpenTofu only knows what it manages);
- reports customer branches that are still waiting for a release (`gitlab/release.py sync`
  brings releases into customer repositories and opens those branches).

`verify` is `plan` with exit status 2 when anything differs, for scheduled checks.

## Tests

- `tofu validate` runs in CI against the provider's schema.
- `tests/test_gitlab_platform.py` runs `configure.py` against an in-memory stand-in for the
  GitLab API, and makes static checks of the OpenTofu files.
- `tests/test_gitlab_policy.py` tests the checks, renders the generated pipeline the way
  OpenTofu does, and runs the simulation against a stand-in that judges jobs with the real checks.
- None of these proves GitLab's behaviour. The local lab (`documentation/hyperv-local.md`) is where
  they meet a real GitLab.
