#!/usr/bin/env bash
# Build the lab from a clean Ubuntu VM and prove the whole platform on it, in one run:
#
#   1. build      scripts/lab/build.sh: Docker, GitLab, private CA, Runner, Nextcloud, Mattermost,
#                 OpenProject, Zammad, secrets
#   2. apply      nextcloud/configure.py: groups, the Team folder, areas, permissions, templates
#                 mattermost/configure.py: team, channels, members, webhooks
#                 openproject/configure.py: groups, projects per product and customer, roles,
#                 the accounts GitLab and the support desk reach it with
#                 zammad/configure.py: administrators, organisations, queues, rules, agents,
#                 notices in chat, the hand-over to developers
#                 gitlab/opentofu: structure, policy pipeline, skeleton (no questions asked)
#      The order matters: each tool leaves behind what the next ones need (an account, a
#      posting address, a token), and GitLab, last, is given all of them.
#   3. check      gitlab/configure.py: the independent checker must find nothing to change
#   4. simulate   gitlab/simulate.py: access rules, merge request rules, one release line,
#                 that release arriving in Nextcloud and being announced in the chat, and a
#                 merge request showing on its work package
#                 nextcloud/simulate.py: who can see and change which documents
#                 mattermost/simulate.py: who can see and write in which channel
#                 openproject/simulate.py: who sees which project and who may create one
#                 zammad/simulate.py: who sees which ticket, notices in chat, a ticket
#                 becoming a work package
#   5. check      every tool again, after the simulation
#
# Run on the lab VM, from the repository:   bash scripts/lab/prove.sh
# It asks for your password twice near the start (sudo, then Ansible's "BECOME password") and
# then runs by itself for about an hour (53 minutes on the Hyper-V lab, 12 Dec 2026).
# Everything is also written to /tmp/matrix-prove.log; copy it elsewhere to keep it, /tmp is
# emptied when the machine restarts.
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

stage "2/5 Apply the structures: documents, chat, planning, support desk, then GitLab"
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
# One line per simulation, as each of them reported it.
sleep 2
grep -E '^[0-9]+ of [0-9]+ scenarios' /tmp/matrix-prove.log || true
if [ "$simulation" = 0 ]; then
  echo "PROVED: built from clean, applied in one run, and every scenario went as the policy says."
else
  echo "NOT PROVED: the simulation reported failures (see above, or /tmp/matrix-prove.log)."
fi
exit "$simulation"
