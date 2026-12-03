#!/usr/bin/env bash
# Run OpenTofu against GitLab with the platform YAML file.
#
#   sudo bash gitlab/opentofu/run.sh plan  gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh apply gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh adopt gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh validate
#
# adopt is for a GitLab that is already in use. A top-level group from the file that
# already exists (for example the sandbox group) is taken under management as it is,
# instead of failing with "already taken". Nothing in GitLab changes; what is inside the
# group is left alone. Run it once, before the first plan.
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
  local known found key id path address adopted=0
  known=$(tofu -chdir="$here" state list 2>/dev/null || true)
  # One line per top-level group of the file that exists in GitLab: "<key> <id> <path>".
  # Asked first and on its own, so that a failure to reach GitLab stops the script.
  found=$(python3 - "$config" "$here/.." <<'PY'
import os, pathlib, sys
sys.path.insert(0, sys.argv[2])
import configure as c
cfg = c.load_config(pathlib.Path(sys.argv[1]))
api = c.Api(os.environ.get("GITLAB_URL") or cfg["gitlab"]["url"], os.environ["GITLAB_TOKEN"], cfg["gitlab"].get("ca_file"))
for key, path in cfg["groups"].items():
    group = api.find(f"/groups/{c.quote(path)}")
    if group and "/" not in group["full_path"]:
        print(key, group["id"], path)
PY
)
  while read -r key id path; do
    [ -n "$key" ] || continue
    address="gitlab_group.top[\"$key\"]"
    if printf '%s\n' "$known" | grep -qxF "$address"; then
      echo "== $path/ is already managed"
      continue
    fi
    echo "== Adopting the existing group $path/ (id $id)"
    tofu -chdir="$here" import -input=false -var "config_file=$config" "$address" "$id" >/dev/null
    adopted=$((adopted + 1))
  done <<<"$found"
  echo "== $adopted group(s) adopted. Now run plan: it shows what would change on them."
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

apply_once() {
  # One change at a time: GitLab fails when two forks of one project are created together.
  # Without MATRIX_AUTO_APPROVE, this shows the plan and asks for "yes" before changing anything.
  #
  # An apply that stops (GitLab not answering, a timeout) is continued, not repeated: OpenTofu
  # remembers what it created. After three attempts the error is real and is left to be read.
  local attempt
  for attempt in 1 2 3; do
    if tofu -chdir="$here" apply -parallelism=1 $approve -var "config_file=$config"; then
      return 0
    fi
    [ "$attempt" = 3 ] && return 1
    echo "== The apply stopped (attempt $attempt of 3). Waiting for GitLab to answer, then continuing."
    wait_for_gitlab || return 1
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
