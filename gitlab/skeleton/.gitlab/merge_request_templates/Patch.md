```yaml
work_item: OP#
type: fix
risk: low            # low | medium | high
db: none             # none | additive | transformational | destructive
specs: []            # SPEC-nnn this change implements or touches
signal: defect       # defect | gap | wrong-rule | hidden-dependency
# allowed_paths: []  # optional: the paths this task may change; the pipeline holds the change to them
```

<!-- For patch/* branches in a customer repository: one product fix, one patch. -->

## Product fix this carries
<!-- Link to the merge request on the product release branch and its tag. -->

## Adaptation made for this customer
<!-- "None" is the expected answer. -->

## Deployment evidence
<!-- Added after production deployment and before this merges to customer/<release>:
     date, who deployed, verification result. A rejected deployment is never merged. -->
