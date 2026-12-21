```yaml
work_item: OP#
type: tech-debt
risk: low            # low | medium | high
db: none             # none | additive | transformational | destructive
specs: []            # SPEC-nnn this change implements or touches
# allowed_paths: []  # optional: the paths this task may change; the pipeline holds the change to them
```

<!-- For changes to specifications, ADRs, fitness functions or protected tests.
     Needs approval from the architects team; the approval-gate job checks it. -->

## Guardrail being changed

## The ADR that authorises it
<!-- A change under docs/fitness/ or tests/architecture/ must change an ADR in the same merge request. -->

## What becomes possible that was not before
