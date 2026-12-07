# Runbook: applying the GitLab operating policy to a GitLab that is already in use

Performed on the GCP reference environment on 2 December 2026, after the same code was proven
on the local lab (`documentation/hyperv-local.md`, `scripts/lab/prove.sh`). GitLab already held
a sandbox group with two projects and one user account; all of it was kept.

Every command is run on the GitLab server unless it says otherwise. `<file>` is the private
platform file (step 3). Nothing here prints a token or password.

| Step | Changes GitLab? |
|---|---|
| 1. Facts | no |
| 2. Runner | one line of runner configuration; a temporary project, removed again |
| 3. Tools, token, private file | adds a token and two files on the server |
| 4. Record and preview | no |
| 5. Backup | creates backup files |
| 6. Adopt and plan | installs OpenTofu; GitLab unchanged |
| 7. Apply | **yes** |
| 8. Verify and store | adds two files to the administrators' project |

Stop after any of steps 1, 4, 5 or 6 and nothing in GitLab has changed.

## Before starting

- Prove the same commit on the lab first: `bash scripts/lab/prove.sh` must end with `PROVED`.
- Never run `gitlab/simulate.py` or `scripts/lab/prove.sh` against a real GitLab. The simulation
  refuses a file that does not say `simulation: {enabled: true}`; the starter file does not.
- Do steps 5 to 8 in one sitting.

## 1. Facts (read-only)

On the GitLab server:

```bash
sudo gitlab-rails runner 'puts Gitlab::VERSION; puts "groups: "+Group.where(parent_id: nil).pluck(:path).join(", "); puts "users: "+User.human.pluck(:username).join(", "); puts "projects: "+Project.all.map(&:full_path).join(", "); puts "runners: "+Ci::Runner.all.map{|r| "#{r.description}(#{r.runner_type}, online=#{r.online?})"}.join(", ")'
python3 -c "import yaml; print('pyyaml ok')"; git --version; df -h / | tail -1
```

On the runner's machine (this pattern leaves out the line that holds the runner's token; do
not use `gitlab-runner list` or `verify`, which print part of it):

```bash
sudo grep -nE '^\s*(concurrent|name|url|executor|image|tls-ca-file|extra_hosts|pull_policy|cpus|memory) ' /etc/gitlab-runner/config.toml
curl -sI https://registry-1.docker.io/v2/ | head -1    # 401 means reachable
curl -sI https://pypi.org/simple/pyyaml/ | head -1     # 200
```

Note which top-level groups exist with a name the file will use (step 6 adopts them), and
which accounts exist (they are used as they are; only accounts listed under `users` are created).

## 2. Runner

Jobs run in containers that do not read the machine's hosts file. If GitLab's name is not in
DNS, give it to the containers. On the runner's machine:

```bash
sudo cp -p /etc/gitlab-runner/config.toml /etc/gitlab-runner/config.toml.before-policy
sudo sed -i '/^    image = "alpine:3.21"$/a\    extra_hosts = ["gitlab.matrix-dev.internal:10.20.0.2"]' /etc/gitlab-runner/config.toml
sudo grep -nE '^\s*(image|extra_hosts) ' /etc/gitlab-runner/config.toml; systemctl is-active gitlab-runner
```

The runner re-reads its configuration by itself; no restart is needed. The check itself is
run in step 3, once the tools are there.

## 3. Tools, token and the private file

```bash
git clone -q https://github.com/<owner>/<repository>.git ~/matrixlab && cd ~/matrixlab
sudo bash scripts/gitlab/create-admin-token.sh
```

The token goes to `/etc/gitlab/matrix-admin-token` (root only, 90 days). To renew it, delete the
file and run the script again.

The private file starts as the starter file, which has no products, customers or accounts:

```bash
sudo install -d -m 700 /etc/matrix-platform
sudo install -m 600 gitlab/platform.starter.yml /etc/matrix-platform/platform.yml
sudoedit /etc/matrix-platform/platform.yml
```

Set `gitlab.url` and `gitlab.ca_file`, and put existing usernames into the teams they belong
to. While there is one administrator doing everything, `leads`, `architects` and
`release-managers` let that person merge, approve protected paths and publish releases.
This file holds real names: it never goes into a public repository.

Now the runner:

```bash
sudo python3 gitlab/runner_check.py --config /etc/matrix-platform/platform.yml
```

It must end with `PASSED`. It works in a temporary project in the administrator's own
namespace and removes it.

## 4. Record and preview (read-only)

```bash
sudo python3 gitlab/status.py    --config /etc/matrix-platform/platform.yml --save /root/gitlab-before.txt
sudo python3 gitlab/configure.py plan --config /etc/matrix-platform/platform.yml
```

The first is the record to roll back to. The second is the independent checker's list of what
would be created or changed. Expect additions, one line of instance settings, and team
invitations into adopted groups. Projects the file does not name must not appear at all.

## 5. Backup

```bash
sudo gitlab-backup create 2>&1 | tail -4
sudo gitlab-ctl backup-etc 2>&1 | tail -2
sudo ls -lh /var/opt/gitlab/backups/ /etc/gitlab/config_backup/ | tail -5
```

The first holds repositories and the database; the second holds the configuration and the
secrets file, without which the first cannot be restored. Both stay on the server's own disk:
they protect against a bad change, not against losing the machine.

## 6. Adopt and plan

```bash
sudo bash gitlab/opentofu/run.sh adopt /etc/matrix-platform/platform.yml
sudo bash gitlab/opentofu/run.sh plan  /etc/matrix-platform/platform.yml 2>&1 | sudo tee /root/tofu-plan.txt | grep -E 'will be|must be|Plan:|No changes|Error|^\s+[~-] |-/\+'
```

`adopt` installs OpenTofu on first use and records each existing top-level group of the file
in OpenTofu's state. It changes nothing in GitLab.

**Go only if all of these hold:**

1. The plan ends with `0 to destroy`.
2. No line starts with `-` and none contains `-/+`.
3. No project appears that the file does not name.
4. Every `~` line on an adopted group is a change you want.
5. The plan agrees with the preview of step 4. (It has a few more items: the policy pipeline's
   project, its file and read access for each team.)

## 7. Apply

```bash
sudo bash gitlab/opentofu/run.sh apply /etc/matrix-platform/platform.yml 2>&1 | sudo tee /root/tofu-apply.txt
```

Do not pipe this through `tail` or `grep`: the question would be hidden. Type `yes` at
`Enter a value:`. On a GitLab whose instance settings were never managed, a second short pass
follows (`0 to add, 1 to change`) and asks again. It must end with:

```
== Verified: GitLab matches platform.yml; nothing is left to change.
```

If it stops with an error, do not repeat it blindly. What was created stays and is remembered.

```bash
sudo grep -A12 'Error:' /root/tofu-apply.txt | head -60; sudo tail -5 /root/tofu-apply.txt
```

## 8. Verify and store

```bash
sudo python3 gitlab/configure.py plan --config /etc/matrix-platform/platform.yml | tail -3
sudo python3 gitlab/status.py --config /etc/matrix-platform/platform.yml | sudo diff /root/gitlab-before.txt - 
sudo python3 gitlab/release.py store --config /etc/matrix-platform/platform.yml
```

- The checker must say `0 to change`.
- The `diff` shows exactly what changed. Projects that existing groups already held must not
  appear in it: same pipeline file, same last activity.
- `store` keeps a copy of the private file as `platform.yml` in the administrators' project
  (`platform/platform-config`) and writes the inventory page beside it. Run it after every apply.

Then sign in and look: the new groups, your own membership of the teams, the adopted group's
projects as they were, and `platform/ci-policy` with its one generated file.

## Afterwards: adding a product, a customer or a person

Edit `/etc/matrix-platform/platform.yml`, then repeat steps 4, 6 (plan only), 7 and 8. The go
criteria are the same every time. A new product gets its repository, skeleton, branch rules,
policy pipeline and token from that one line. After a product publishes a release, run
`sudo python3 gitlab/release.py sync --config /etc/matrix-platform/platform.yml`.

## Rollback

In order of preference:

1. **Stop before step 7.** Nothing has changed.
2. **Undo specific changes** using `/root/gitlab-before.txt`:
   - instance settings: Admin area > Settings > General;
   - an adopted group: its Settings, and remove the invited teams under Manage > Members;
   - new groups: delete them (nothing else depends on them);
   - the runner: `sudo cp -p /etc/gitlab-runner/config.toml.before-policy /etc/gitlab-runner/config.toml`.
   OpenTofu will not delete groups, projects or accounts for you; that is deliberate.
3. **Restore the backup of step 5.** Returns GitLab to that moment, including everything done
   since, and needs a short outage. Follow GitLab's restore procedure for the installed version.

If the web interface locks you out, the server's shell still works:
`sudo gitlab-rake "gitlab:password:reset[root]"` and `sudo gitlab-rails console` for settings.

## What the reference environment looked like afterwards

- Groups `teams` (six teams), `products`, `customers`, `platform`, and the adopted sandbox
  group with its two existing projects untouched.
- Projects `platform/platform-config` and `platform/ci-policy`. No products, no customers, no
  accounts created.
- Instance: sign-up off and two-factor enforced (as before); new accounts cannot create
  personal projects or groups; nothing can be made public.
- 82 items created, none changed on existing projects, none destroyed.
