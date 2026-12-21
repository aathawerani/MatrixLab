```yaml
work_item: OP#
type: feature
risk: low            # low | medium | high
db: none             # none | additive | transformational | destructive
specs: []            # SPEC-nnn this change implements or touches
# allowed_paths: []  # optional: the paths this task may change; the pipeline holds the change to them
```

<!-- Keep the block above first and keep it true: the pipeline compares it with the labels
     (type::, risk::, db::) and with the files changed. Title: OP#<id> short description. -->

## What and why

## Specifications
<!-- Which SPEC does this implement? What is still an assumption (docs/decisions.md)? -->

## Architecture impact
<!-- New dependency, crossed boundary or external integration? Then an ADR or diagram changes too. -->

## Release note
