# GitLab configuration as code

Sets up a self-managed GitLab according to
[`documentation/gitlab-operating-policy.md`](../documentation/gitlab-operating-policy.md), from one
YAML file. `platform.example.yml` describes a fictional company; copy it and change it.

| Part | Role |
|---|---|
| `opentofu/` | **Applies everything**: instance settings, teams, access, projects, forks, protected branches and tags, merge settings, labels, the policy pipeline, the repository skeleton |
| `policy/` | **The policy pipeline**: the checks every merge request must pass, and the pipeline that runs them |
| `skeleton/` | **What a new product repository starts with**: folders, merge request templates, protected paths, `AGENTS.md` |
| `configure.py` | **Independent check** of the same file, written separately against GitLab's API. Reports what OpenTofu cannot see, and creates customer branches from product tags |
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
- **Apply verifies itself.** After applying, `run.sh` plans again and repeats the apply if anything
  is still pending, and only then prints `Verified`. On a new GitLab the instance settings
  (sign-up off, project limits) take effect on the second pass; the lab found that.
- **Drift.** A setting changed by hand in GitLab shows up in the next `plan`.
- **Roles inside teams.** GitLab gives a member of an invited team the lower of two roles: their
  role inside the team, and the role the team was invited with. Members are therefore given the
  highest role their team is invited with (leads are Maintainers inside `teams/leads`). The lab
  simulation found this: with every member a Developer, no lead could merge.

## The policy pipeline

GitLab Free does not enforce approvals or code owners, so a pipeline does it.

- OpenTofu creates the project `<admin group>/ci-policy` and writes `policy.gitlab-ci.yml` into
  it, generated from `policy/`. Every product and customer repository is set to use that file
  as its pipeline configuration, so a merge request cannot remove or weaken the policy jobs.
  The central file then includes the repository's own `.gitlab-ci.yml`.
- Two jobs run on every merge request:
  - `merge-request-checks`: work item in branch and title, the merge request block, labels that
    agree with it, agents staying within their allowed paths, declared database changes, and an
    ADR accompanying any guardrail change.
  - `approval-gate`: approval by a person who is not the author and not an agent, and by a member
    of the owning team for each protected path (`.gitlab/protected-paths.yml`, read from the
    target branch). Run it again after approving.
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

## Prove it (lab only)

```bash
sudo python3 gitlab/simulate.py --config gitlab/platform.example.yml
```

Acts as the example developer, lead, architect and agent, and tries each rule: direct pushes,
tags, isolated customers, merge requests with a missing work item, wrong labels, a guardrail
change without an ADR, an agent outside its paths, merging without approval, self-approval,
approval by an agent, and a protected path approved by the wrong team. Prints PASS or FAIL per
scenario. It writes test data and runs only when the YAML says `simulation: {enabled: true}`.

## Check it independently

```bash
sudo python3 gitlab/configure.py plan --config gitlab/platform.example.yml
```

After `tofu apply` this should report nothing to change. If it does report a difference, the
two implementations disagree about what the file means, and one of them has a fault.

It additionally:

- warns about members, shared groups and protection rules that exist in GitLab but not in the
  file (OpenTofu only knows what it manages);
- with `apply`, creates `customer/<release>` from tag `v<release>.0` in each customer fork for
  releases marked `active`, once the tag is in the fork. A fork only contains the tags that
  existed when it was created; bringing later tags in is not automated yet.

`verify` is `plan` with exit status 2 when anything differs, for scheduled checks.

## Tests

- `tofu validate` runs in CI against the provider's schema.
- `tests/test_gitlab_platform.py` runs `configure.py` against an in-memory stand-in for the
  GitLab API, and makes static checks of the OpenTofu files.
- `tests/test_gitlab_policy.py` tests the checks, renders the generated pipeline the way
  OpenTofu does, and runs the simulation against a stand-in that judges jobs with the real checks.
- None of these proves GitLab's behaviour. The local lab (`documentation/hyperv-local.md`) is where
  they meet a real GitLab.
