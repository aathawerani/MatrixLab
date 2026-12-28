# Rules for coding agents

Read this file first, every time.

## Before changing anything
1. Read the specification named in the task (`docs/specs/`) and the ADRs it lists (`docs/adr/`).
2. Change only the paths the task allows. When the task names them, list them in the merge
   request as `allowed_paths`; the pipeline compares them with what you changed.
3. If something is not specified, do not guess silently: add the assumption to
   `docs/decisions.md` and mention it in the merge request.
4. Use the product's words. `docs/specs/glossary.yaml` gives each term one meaning and lists
   the words to avoid for it: use the term, in specifications, code and messages alike. A
   word you need that is not there is proposed as a new entry, not quietly introduced.

## Never
- Never change a test under `tests/acceptance/` or `tests/architecture/` to make it pass.
  A failing protected test is a defect in the change.
- Never change `docs/specs/`, `docs/adr/`, `docs/fitness/`, `.gitlab/` or `.gitlab-ci.yml`
  unless the task says so explicitly.
- Never push to `main`, `release/*` or `customer/*`. Work on `<kind>/WP-<id>-<short-name>`
  and open a merge request titled `OP#<id> <description>`.

## Done means
- The merge request block is filled in and true.
- Build, tests and policy checks pass.
- Specifications, ADRs or diagrams are updated when behaviour or structure changed.

## This product
<!-- Stack, how to build and test, module boundaries. Keep it short and current. -->
