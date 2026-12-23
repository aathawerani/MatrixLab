#!/usr/bin/env python3
"""Which Docker networks on this machine lie outside the ranges Docker is now allowed to use.

    python3 networks_outside.py 10.251.0.0/24 10.251.128.0/17

Changing Docker's address ranges moves its bridge when Docker restarts, but a network a Compose
project made earlier keeps the addresses it was given. This lists those, as JSON:

    {"projects": ["zammad"], "others": ["somebody-made-this-by-hand"]}

`projects` are Compose projects with a network outside the ranges: taking such a project down
(its data stays) and starting it again gives it a network from the new ranges. `others` are
networks nobody's Compose file owns; they are reported and left alone.
"""
from __future__ import annotations

import ipaddress
import json
import subprocess
import sys

BUILT_IN = {"bridge", "host", "none"}          # Docker's own; the bridge moves with the daemon's setting


def outside(networks: list[dict], allowed: list[str]) -> dict[str, list[str]]:
    ranges = [ipaddress.ip_network(a) for a in allowed]
    projects, others = set(), set()
    for network in networks:
        if network.get("Name") in BUILT_IN or network.get("Driver") != "bridge":
            continue
        for config in (network.get("IPAM") or {}).get("Config") or []:
            try:
                subnet = ipaddress.ip_network(config.get("Subnet"))
            except (ValueError, TypeError):
                continue
            if subnet.version != 4 or any(subnet.subnet_of(r) for r in ranges if r.version == 4):
                continue
            project = (network.get("Labels") or {}).get("com.docker.compose.project")
            (projects if project else others).add(project or network.get("Name"))
    return {"projects": sorted(projects), "others": sorted(others)}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    names = subprocess.run(["docker", "network", "ls", "-q"], check=True, capture_output=True, text=True).stdout.split()
    networks = json.loads(subprocess.run(["docker", "network", "inspect", *names], check=True, capture_output=True,
                                         text=True).stdout) if names else []
    print(json.dumps(outside(networks, argv)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
