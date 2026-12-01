# GitLab configuration as code

Sets up a self-managed GitLab according to
[`documentation/gitlab-operating-policy.md`](../documentation/gitlab-operating-policy.md), from one
YAML file. `platform.example.yml` describes a fictional company; copy it and change it.

| Part | Role |
|---|---|
| `opentofu/` | **Applies the structure**: instance settings, teams, access, projects, forks, protected branches and tags, merge settings, labels |
| `configure.py` | **Independent check** of the same file, written separately against GitLab's API. Reports what OpenTofu cannot see, and creates customer branches from product tags |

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
- **Drift.** A setting changed by hand in GitLab shows up in the next `plan`.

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
- Neither proves GitLab's behaviour. The local lab (`documentation/hyperv-local.md`) is where
  both meet a real GitLab.
