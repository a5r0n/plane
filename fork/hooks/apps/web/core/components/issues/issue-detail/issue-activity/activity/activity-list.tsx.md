**Edit:** `case "step"` renders `IssueStepActivity`

**Why:** Step writes show in the item's activity

**Edit:** render custom property changes (`custom_fields` case)

**Why:** value changes otherwise show as nothing in the history

**Edit:** render GitHub webhook rows (`github` case)

**Why:** PR merges, closes, reviews and CI verdicts show in the item's history

**Edit:** a block's rows render `IssueBlockActivity` before the switch

**Why:** step blocks log their own text under the `blocked_by` and `blocking` fields, which upstream reads as whole-item relations
