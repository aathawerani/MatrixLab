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
# VM, not in this repository: it describes somebody's network, not the lab.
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
  echo "Names resolve."
else
  echo "Names do NOT resolve with this setting. Try the other one." >&2
  exit 1
fi
