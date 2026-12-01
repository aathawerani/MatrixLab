# Fitness functions

One file per rule, `FF-nnn-short-name.md`: the automated check that enforces an ADR or a
specification, and where it runs (`tests/architecture/`).

A fitness function is relaxed only together with the ADR that authorises it: a merge request
that changes this folder must also change `docs/adr/`.
