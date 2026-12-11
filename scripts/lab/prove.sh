#!/usr/bin/env bash
# Build the lab from a clean Ubuntu VM and prove the GitLab operating policy on it, in one run:
#
#   1. build      scripts/lab/build.sh: Docker, GitLab, private CA, Runner, Nextcloud, Mattermost, OpenProject, secrets
#   2. apply      nextcloud/configure.py: groups, the Team folder, areas, permissions, templates
#                 mattermost/configure.py: team, channels, members, webhooks
#                 openproject/configure.py: groups, projects per product and customer, roles
#                 gitlab/opentofu: structure, policy pipeline, skeleton (no questions asked)
#   3. check      gitlab/configure.py: the independent checker must find nothing to change
#   4. simulate   gitlab/simulate.py: access rules, merge request rules, one release line,
#                 and that release arriving in Nextcloud and being announced in the chat
#                 nextcloud/simulate.py: who can see and change which documents
#                 mattermost/simulate.py: who can see and write in which channel
#   5. check      every tool again, after the simulation
#
# Run on the lab VM, from the repository:   bash scripts/lab/prove.sh
# Takes about an hour. Everything is also written to /tmp/matrix-prove.log.
#
# FOR A DISPOSABLE LAB ONLY: it applies without asking and writes simulation data.
#
# On a network that blocks the VM's DNS servers, name one that works:
#   MATRIX_LAB_DNS=<address> bash scripts/lab/prove.sh        (interface: MATRIX_LAB_DNS_IF, default eth0)
set -euo pipefail

cd "$(dirname "$0")/../.."
config=gitlab/platform.example.yml
exec > >(tee /tmp/matrix-prove.log) 2>&1

stage() { printf '\n========== %s  (%s)\n' "$1" "$(date +%H:%M:%S)"; network; }
network() {
  # A runtime DNS setting is lost whenever the network service restarts; set it before each stage.
  [ -z "${MATRIX_LAB_DNS:-}" ] || sudo resolvectl dns "${MATRIX_LAB_DNS_IF:-eth0}" "$MATRIX_LAB_DNS"
}

sudo -v
( while sudo -n true 2>/dev/null; do sleep 60; done ) &
keepalive=$!

# Ubuntu's automatic updates start soon after boot, hold the package lock and can restart the
# network. Pause them for the run and wait for any update already under way.
timers="apt-daily.timer apt-daily-upgrade.timer"
sudo systemctl stop $timers unattended-upgrades.service 2>/dev/null || true
trap 'kill $keepalive 2>/dev/null || true; sudo systemctl start $timers 2>/dev/null || true' EXIT
network
sudo apt-get -o DPkg::Lock::Timeout=900 install -y git >/dev/null

stage "1/5 Build the machine"
bash scripts/lab/build.sh

stage "2/5 Apply the Nextcloud and Mattermost structures, then the GitLab structure and policy"
# Nextcloud and Mattermost first: they create the account release pipelines publish with and
# the addresses they announce to, and GitLab is then given both.
sudo python3 nextcloud/configure.py apply --config "$config"
sudo python3 mattermost/configure.py apply --config "$config"
sudo python3 openproject/configure.py apply --config "$config"
sudo python3 zammad/configure.py apply --config "$config"
sudo MATRIX_AUTO_APPROVE=1 bash gitlab/opentofu/run.sh apply "$config" | grep --line-buffered -v 'known after apply'

stage "3/5 Independent check"
sudo python3 gitlab/configure.py plan --config "$config" | tail -8

stage "4/5 Simulation"
simulation=0
sudo python3 gitlab/simulate.py --config "$config" || simulation=$?
sudo python3 nextcloud/simulate.py --config "$config" || simulation=$?
sudo python3 mattermost/simulate.py --config "$config" || simulation=$?
sudo python3 openproject/simulate.py --config "$config" || simulation=$?
sudo python3 zammad/simulate.py --config "$config" || simulation=$?

stage "5/5 Still consistent after the simulation"
sudo bash gitlab/opentofu/run.sh plan "$config" | grep -E 'will be|must be|Plan:|No changes|Error' || true
sudo python3 gitlab/configure.py plan --config "$config" | tail -4
sudo python3 gitlab/release.py plan --config "$config" | tail -3
sudo python3 nextcloud/configure.py plan --config "$config" | tail -2
sudo python3 mattermost/configure.py plan --config "$config" | tail -2
sudo python3 openproject/configure.py plan --config "$config" | tail -2
sudo python3 zammad/configure.py plan --config "$config" | tail -2

printf '\n========== Result  (%s)\n' "$(date +%H:%M:%S)"
if [ "$simulation" = 0 ]; then
  echo "PROVED: built from clean, applied in one run, and every scenario went as the policy says."
else
  echo "NOT PROVED: the simulation reported failures (see above, or /tmp/matrix-prove.log)."
fi
exit "$simulation"
