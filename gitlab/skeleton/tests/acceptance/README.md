# Acceptance tests

Derived from the specifications in `docs/specs/`. Protected: a test here changes only when
its specification changes, never to make code pass.

The layout follows the specifications, so that a failing test leads straight to its rule:

```
tests/acceptance/
  PAY-F-01.02/                  one folder per feature
    PAY-US-01.02.01.<ext>       one file per user story
    PAY-US-01.02.02.<ext>
```

One test for each acceptance test of the story. The test carries the acceptance test's ID
(`PAY-AT-0031`) in its name and as a tag, and nothing else identifies it. Every acceptance
test in a specification has exactly one test here, and every test here names an acceptance
test that exists.

A module's own unit tests are not here: they live in the module's folder, under `tests/`.
