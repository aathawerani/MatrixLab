```yaml
work_item: OP#
type: customer-change
risk: low            # low | medium | high
db: none             # none | additive | transformational | destructive
specs: []            # SPEC-nnn this change implements or touches
ai_assisted: false
# allowed_paths: []  # required when ai_assisted is true
```

<!-- For change/* branches in a customer repository. Labels: type::customer-change,
     scope::customer-only, risk::, db::. Customer code never merges back into the product. -->

## What the customer needs

## Why this cannot be configuration or a feature flag

## Specification delta
<!-- The file under customer/specs/deltas/ (ADDED / MODIFIED / REMOVED against the product release). -->

## Owner
<!-- Who maintains this through upgrades. Add a line to customer/CUSTOMIZATIONS.md. -->
