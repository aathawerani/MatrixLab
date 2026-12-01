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

case "$action" in
  plan)  tofu -chdir="$here" plan  -input=false -var "config_file=$config" ;;
  # apply shows the plan again and asks for "yes" before changing anything
  # One change at a time: GitLab fails when two forks of one project are created together.
  apply) tofu -chdir="$here" apply -parallelism=1 -var "config_file=$config" ;;
  *) echo "unknown action: $action" >&2; exit 1 ;;
esac
