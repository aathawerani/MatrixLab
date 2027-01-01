# Fitness functions

One file per rule, `FF-<number>-<short-name>.md`: the automated check that holds an ADR or an
invariant, and where it runs (`tests/architecture/`, one test per file here, named by its
number).

**What needs one.** An acceptance test shows that the product does something. Some rules are
about how the code is put together, and no behaviour shows whether they hold: a module that
must not depend on another, the one place from which outside systems may be called, names
and types the database may use, "every administrative operation writes an audit entry". Each
such rule gets a file here. If a specification describes the tool that runs these checks,
that specification stays; the files here are the individual rules the tool enforces.

An invariant or rule held this way names the file under `validatedBy`.

A fitness function is relaxed only together with the ADR that authorises it: a merge request
that changes this folder must also change `docs/adr/`.
