#!/usr/bin/env bash
# Run OpenTofu against GitLab with the platform YAML file.
#
#   sudo bash gitlab/opentofu/run.sh plan  gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh apply gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh validate
#
# Run as root so the administrator token file can be read (or set GITLAB_TOKEN yourself).
# Installs OpenTofu from its official package repository if it is missing. The state
# file is kept outside the repository, in MATRIX_STATE_DIR (default /var/lib/matrix-platform).
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
action=${1:?plan, apply or validate}
config=${2:-}
state_dir=${MATRIX_STATE_DIR:-/var/lib/matrix-platform}

if ! command -v tofu >/dev/null 2>&1; then
  echo "== Installing OpenTofu"
  installer=$(mktemp)
  curl --proto '=https' --tlsv1.2 -fsSL https://get.opentofu.org/install-opentofu.sh -o "$installer"
  chmod +x "$installer"
  # Ubuntu's automatic updates often hold the package lock just after boot: retry.
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    "$installer" --install-method deb && break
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

case "$action" in
  plan)  tofu -chdir="$here" plan  -input=false -var "config_file=$config" ;;
  apply)
    # One change at a time: GitLab fails when two forks of one project are created together.
    # apply shows the plan and asks for "yes" before changing anything.
    tofu -chdir="$here" apply -parallelism=1 $approve -var "config_file=$config"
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
      tofu -chdir="$here" apply -parallelism=1 $approve -var "config_file=$config"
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
