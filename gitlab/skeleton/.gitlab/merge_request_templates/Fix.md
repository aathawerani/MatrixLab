```yaml
work_item: OP#
type: fix
risk: low            # low | medium | high
db: none             # none | additive | transformational | destructive
specs: []            # SPEC-nnn this change implements or touches
signal: defect       # defect | gap | wrong-rule | hidden-dependency
backport_to: []      # release branches that also need this fix
ai_assisted: false
# allowed_paths: []  # required when ai_assisted is true
```

<!-- Labels: type::fix, risk::, db::, signal::, and backport::needed or backport::not-applicable. -->

## Defect and cause

## Classification
<!-- defect: the code broke a rule the specification states.
     gap: the specification was silent. wrong-rule: the specification was wrong.
     hidden-dependency: something outside the stated boundary was relied on. -->

## Regression test
<!-- The test that fails without this fix. -->

## Backports
