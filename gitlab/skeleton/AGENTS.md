# Rules for coding agents

Read this file first, every time.

## Before changing anything
1. Read the specification named in the task (`docs/specs/`) and the ADRs it lists (`docs/adr/`).
2. Change only the paths the task allows. The merge request lists them as `allowed_paths`
   and the pipeline compares them with what you changed.
3. If something is not specified, do not guess silently: add the assumption to
   `docs/decisions.md` and mention it in the merge request.

## Never
- Never change a test under `tests/acceptance/` or `tests/architecture/` to make it pass.
  A failing protected test is a defect in the change.
- Never change `docs/specs/`, `docs/adr/`, `docs/fitness/`, `.gitlab/` or `.gitlab-ci.yml`
  unless the task says so explicitly.
- Never push to `main`, `release/*` or `customer/*`. Work on `<kind>/WP-<id>-<short-name>`
  and open a merge request titled `OP#<id> <description>`.

## Done means
- The merge request block is filled in and true, with `ai_assisted: true` and the `ai::assisted` label.
- Build, tests and policy checks pass.
- Specifications, ADRs or diagrams are updated when behaviour or structure changed.

## This product
<!-- Stack, how to build and test, module boundaries. Keep it short and current. -->
