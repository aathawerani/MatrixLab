#!/usr/bin/env bash
# Point the lab VM at a DNS server that works on the network the host is on today.
#
#   bash scripts/lab/dns.sh            show what is in use
#   bash scripts/lab/dns.sh home       public resolvers (the default for the lab)
#   bash scripts/lab/dns.sh office     the address saved for the office network
#   bash scripts/lab/dns.sh office <address>    save that address for the office, then use it
#
# Some networks block outside DNS servers, and the lab VM must then use the local one. The
# setting lasts until the VM restarts. The office address is kept in ~/.matrix-lab-dns on the
# VM, not in this repository: it describes somebody's network, not the lab. A rebuild from a
# clean machine loses that file; give the address again (prove.sh saves the one it is given).
#
# The VM resolving names is not enough: pipeline jobs and the applications run in containers.
# Where the DNS server's address lies inside one of Docker's own networks, containers look for
# it on that network and never reach it, although the VM itself resolves. This script checks
# for that, and asks a container to resolve a name when an image that can is on the machine.
set -euo pipefail
interface=${MATRIX_LAB_DNS_IF:-eth0}
saved="$HOME/.matrix-lab-dns"

case "${1:-show}" in
  show) ;;
  home) sudo resolvectl dns "$interface" 1.1.1.1 8.8.8.8 ;;
  office)
    if [ -n "${2:-}" ]; then printf '%s\n' "$2" > "$saved"; fi
    [ -s "$saved" ] || { echo "No office address saved yet. Run: bash scripts/lab/dns.sh office <address>" >&2; exit 1; }
    sudo resolvectl dns "$interface" "$(cat "$saved")"
    ;;
  *) echo "usage: dns.sh [home | office [address]]" >&2; exit 1 ;;
esac
resolvectl dns "$interface"
if resolvectl query -4 github.com >/dev/null 2>&1; then
  echo "Names resolve on the VM."
else
  echo "Names do NOT resolve with this setting. Try the other one." >&2
  exit 1
fi

command -v docker >/dev/null 2>&1 || exit 0      # nothing runs in containers yet

# A DNS server whose address the VM would look for on a Docker network: containers cannot reach it.
hidden=""
for server in $(resolvectl dns "$interface" | sed 's/^[^:]*://'); do
  device=$(ip -o route get "$server" 2>/dev/null | sed -n 's/.* dev \([^ ]*\).*/\1/p')
  case "$device" in docker0|br-*) hidden="$hidden $server($device)" ;; esac
done
if [ -n "$hidden" ]; then
  cat >&2 <<EOF
Containers CANNOT resolve names: the DNS server$hidden has an address inside one of Docker's
own networks, so pipeline jobs and the applications look for it there and never reach it.
Give Docker ranges this network does not use: docker_network in the environment's topology
(environments/hyperv/lab/topology.yml), then bash scripts/lab/build.sh. That restarts Docker
and every application.
EOF
  exit 1
fi

# Ask a container. Any image on the machine that has getent will do; none is downloaded.
for image in $(sudo docker image ls --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep -v '<none>' | head -8); do
  status=0
  sudo timeout 40 docker run --rm --entrypoint getent "$image" hosts github.com >/dev/null 2>&1 || status=$?
  case "$status" in
    0) echo "Names resolve in a container ($image)."; exit 0 ;;
    125|126|127) continue ;;                     # this image has no getent, or cannot start it
    *) echo "Names do NOT resolve in a container ($image), although they do on the VM. Pipeline jobs will fail." >&2
       echo "Compare the DNS server above with Docker's networks: sudo docker network inspect bridge" >&2
       exit 1 ;;
  esac
done
echo "Not asked in a container: no image on this machine that can. The addresses do not collide."
