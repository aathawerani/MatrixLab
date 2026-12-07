#!/usr/bin/env bash
# Run OpenTofu against GitLab with the platform YAML file.
#
#   sudo bash gitlab/opentofu/run.sh plan  gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh apply gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh adopt gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh validate
#
# adopt is for a GitLab that is already in use, and for recovering from an interrupted apply.
# A group or project from the file that already exists (for example the sandbox group) is
# taken under management as it is, instead of failing with "already taken". Nothing in GitLab
# changes; what is inside a group that the file does not name is left alone. Run it before
# the first plan on a GitLab in use; apply runs it by itself when it has to continue.
#
# Run as root so the administrator token file can be read (or set GITLAB_TOKEN yourself).
# Installs OpenTofu from its official package repository if it is missing. The state
# file is kept outside the repository, in MATRIX_STATE_DIR (default /var/lib/matrix-platform).
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
action=${1:?plan, apply, adopt or validate}
config=${2:-}
state_dir=${MATRIX_STATE_DIR:-/var/lib/matrix-platform}

if ! command -v tofu >/dev/null 2>&1; then
  echo "== Installing OpenTofu"
  installer=$(mktemp)
  curl --proto '=https' --tlsv1.2 -fsSL https://get.opentofu.org/install-opentofu.sh -o "$installer"
  chmod +x "$installer"
  # Ubuntu's automatic updates often hold the package lock just after boot: retry.
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    # NEEDRESTART_SUSPEND: installing a package must not restart running services. On Ubuntu,
    # "needrestart" otherwise restarts every service that uses an updated library, GitLab
    # included, at the very moment the apply is about to start.
    NEEDRESTART_SUSPEND=1 DEBIAN_FRONTEND=noninteractive "$installer" --install-method deb && break
    [ "$attempt" = 10 ] && { echo "OpenTofu could not be installed." >&2; exit 1; }
    echo "== The package manager is busy; trying again in 30 seconds ($attempt/10)"
    sleep 30
  done
  rm -f "$installer"
fi

install -d -m 700 "$state_dir"
export TF_DATA_DIR="$state_dir/.terraform"
export TF_IN_AUTOMATION=1
tofu -chdir="$here" init -input=false -backend-config="path=$state_dir/gitlab.tfstate" >/dev/null

if [ "$action" = validate ]; then
  exec tofu -chdir="$here" validate
fi

[ -n "$config" ] || { echo "usage: run.sh plan|apply <platform.yml>" >&2; exit 1; }
config=$(realpath "$config")

if [ -z "${GITLAB_TOKEN:-}" ]; then
  token_file=$(python3 -c "import yaml,sys; print(yaml.safe_load(open(sys.argv[1]))['gitlab'].get('token_file',''))" "$config")
  [ -r "$token_file" ] || { echo "Cannot read the token file '$token_file'. Run with sudo, or set GITLAB_TOKEN." >&2; exit 1; }
  GITLAB_TOKEN=$(tr -d '\n' < "$token_file")
  export GITLAB_TOKEN
fi

# MATRIX_AUTO_APPROVE=1 applies without asking. For a disposable lab only (scripts/lab/prove.sh).
approve=""
[ "${MATRIX_AUTO_APPROVE:-}" = "1" ] && approve="-auto-approve"

pending() {
  # 0 = GitLab matches the file, 2 = something is still to change, anything else = error
  set +e
  tofu -chdir="$here" plan -input=false -detailed-exitcode -var "config_file=$config" >"$state_dir/last-plan.txt" 2>&1
  local code=$?
  set -e
  return $code
}

adopt() {
  # Take under management what the file names and GitLab already has, but OpenTofu's state does
  # not know: groups and projects that existed before (a GitLab already in use), and anything a
  # previous apply created without hearing back (GitLab stopped answering mid-request).
  # Nothing in GitLab changes. A skeleton file is adopted only if it is exactly ours.
  local known found address id label adopted=0
  known=$(tofu -chdir="$here" state list 2>/dev/null || true)
  # One line per such object: "<address><TAB><id><TAB><what it is>". Asked first and on its
  # own, so that a failure to reach GitLab stops the script.
  found=$(python3 - "$config" "$here/.." <<'PY'
import base64, os, pathlib, sys
sys.path.insert(0, sys.argv[2])
import configure as c
cfg = c.load_config(pathlib.Path(sys.argv[1]))
api = c.Api(os.environ.get("GITLAB_URL") or cfg["gitlab"]["url"], os.environ["GITLAB_TOKEN"], cfg["gitlab"].get("ca_file"))
g = cfg["groups"]
customers = cfg.get("customers") or {}

def group(address, path):
    found = api.find(f"/groups/{c.quote(path)}")
    if found and found["full_path"] == path:
        print(address, found["id"], f"group {path}/", sep="\t")

def project(address, path):
    found = api.find(f"/projects/{c.quote(path)}")
    if found and found["path_with_namespace"] == path:
        print(address, found["id"], f"project {path}", sep="\t")
    return found

for key, path in g.items():
    group(f'gitlab_group.top["{key}"]', path)
teams = list(cfg["teams"]) + [name for name, entry in customers.items() if (entry or {}).get("isolated")]
for team in teams:
    group(f'gitlab_group.team["{team}"]', f"{g['teams']}/{team}")
project("gitlab_project.platform_config", f"{g['admin']}/platform-config")
project("gitlab_project.ci_policy", f"{g['admin']}/ci-policy")
skeleton = pathlib.Path(sys.argv[2]) / "skeleton"
for name in cfg.get("products") or {}:
    found = project(f'gitlab_project.product["{name}"]', f"{g['products']}/{name}")
    for path in sorted(skeleton.rglob("*")) if found else []:
        if not path.is_file():
            continue
        relative = path.relative_to(skeleton).as_posix()
        have = api.find(f"/projects/{found['id']}/repository/files/{c.quote(relative)}", {"ref": "main"})
        if have and base64.b64decode(have["content"]) == path.read_bytes():
            print(f'gitlab_repository_file.skeleton["{name}:{relative}"]', f"{found['id']}:main:{relative}",
                  f"file {relative} in {g['products']}/{name}", sep="\t")
for customer, entry in customers.items():
    group(f'gitlab_group.customer["{customer}"]', f"{g['customers']}/{customer}")
    for name in (entry or {}).get("products") or {}:
        project(f'gitlab_project.fork["{customer}/{name}"]', f"{g['customers']}/{customer}/{name}")
    if (entry or {}).get("deployment"):
        project(f'gitlab_project.deployment["{customer}"]', f"{g['customers']}/{customer}/deployment")
PY
)
  while IFS=$'\t' read -r address id label; do
    [ -n "$address" ] || continue
    # A here-string, not a pipe: with pipefail, grep leaving at the first match can make a
    # long list look like "not found", and a managed object would be imported a second time.
    if grep -qxF -- "$address" <<<"$known"; then
      continue
    fi
    echo "== Adopting the existing $label"
    tofu -chdir="$here" import -input=false -var "config_file=$config" "$address" "$id" >/dev/null
    adopted=$((adopted + 1))
  done <<<"$found"
  echo "== $adopted existing item(s) adopted."
}

wait_for_gitlab() {
  # GitLab can stop answering for a moment under load or after a restart. Wait until its API
  # answers three times in a row, for at most ten minutes.
  python3 - "$config" "$here/.." <<'PY'
import os, pathlib, sys, time
sys.path.insert(0, sys.argv[2])
import configure as c
cfg = c.load_config(pathlib.Path(sys.argv[1]))
api = c.Api(os.environ.get("GITLAB_URL") or cfg["gitlab"]["url"], os.environ["GITLAB_TOKEN"], cfg["gitlab"].get("ca_file"))
deadline, good = time.time() + 600, 0
while time.time() < deadline:
    try:
        api.get("/version")
        good += 1
        if good == 3:
            sys.exit(0)
    except Exception:
        good = 0
    time.sleep(10)
print("GitLab did not answer for ten minutes.", file=sys.stderr)
sys.exit(1)
PY
}

confirm() {
  # Show what would change and ask once. The question is written to the terminal itself, so it
  # is seen even when the output of this script is piped into another command. Returns 0 to go
  # ahead, 1 when there is nothing to do, and stops the script when the answer is not "yes".
  local plan="$state_dir/next.tfplan" code answer
  set +e
  tofu -chdir="$here" plan -input=false -detailed-exitcode -out="$plan" -var "config_file=$config"
  code=$?
  set -e
  if [ "$code" != 2 ]; then
    rm -f "$plan"
    [ "$code" = 0 ] && return 1
    exit 1
  fi
  if { : >/dev/tty; } 2>/dev/null; then
    printf '\nApply these changes? Only "yes" is accepted: ' >/dev/tty
    read -r answer </dev/tty || answer=""
  else
    echo "No terminal to ask on. Set MATRIX_AUTO_APPROVE=1 to apply without a question." >&2
    exit 1
  fi
  if [ "$answer" != yes ]; then
    rm -f "$plan"
    echo "== Not applied. Nothing was changed."
    exit 0
  fi
  return 0
}

apply_once() {
  # One change at a time: GitLab fails when two forks of one project are created together.
  # Without MATRIX_AUTO_APPROVE, the plan is shown and "yes" is asked for once, before anything
  # changes. Saying anything else ends the run: it is not an error and nothing is retried.
  #
  # An apply that stops (GitLab not answering, a timeout) is continued, not repeated: OpenTofu
  # remembers what it created. After three attempts the error is real and is left to be read.
  local attempt plan="$state_dir/next.tfplan" ok
  rm -f "$plan"
  if [ -z "$approve" ]; then
    confirm || return 0
  fi
  for attempt in 1 2 3; do
    ok=1
    if [ -f "$plan" ]; then
      # Exactly the plan that was shown and approved. The file holds secrets: it lives in the
      # root-only state folder and is removed as soon as it has been used.
      tofu -chdir="$here" apply -parallelism=1 "$plan" || ok=0
      rm -f "$plan"
    else
      tofu -chdir="$here" apply -parallelism=1 -auto-approve -var "config_file=$config" || ok=0
    fi
    [ "$ok" = 1 ] && return 0
    [ "$attempt" = 3 ] && return 1
    echo "== The apply stopped (attempt $attempt of 3). Waiting for GitLab to answer, then continuing."
    wait_for_gitlab || return 1
    # A request GitLab completed but never confirmed leaves something OpenTofu does not know
    # about, and the next attempt would fail with "already taken". Take such things over.
    adopt
  done
}

case "$action" in
  adopt) adopt ;;
  plan)  tofu -chdir="$here" plan  -input=false -var "config_file=$config" ;;
  apply)
    wait_for_gitlab
    apply_once
    # Never report success while something is still pending. On a new GitLab the instance
    # settings (sign-up, project limits) only take effect on a second pass.
    for pass in 2 3; do
      if pending; then
        echo "== Verified: GitLab matches $(basename "$config"); nothing is left to change."
        exit 0
      elif [ $? -ne 2 ]; then
        cat "$state_dir/last-plan.txt" >&2
        exit 1
      fi
      echo "== Some settings are still pending after that pass. Pass $pass:"
      apply_once
    done
    if pending; then
      echo "== Verified: GitLab matches $(basename "$config"); nothing is left to change."
    else
      echo "== GitLab still differs from the file after three passes. See $state_dir/last-plan.txt" >&2
      exit 1
    fi
    ;;
  *) echo "unknown action: $action" >&2; exit 1 ;;
esac
