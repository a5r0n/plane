**Edit:** import `record_provenance`; call it right after the `bulk_create` in `issue_activity`

**Why:** `bulk_create` skips `post_save`, so this is the only exact link from the task's provenance header to the rows it wrote (FORK.md, Activity API)

**Edit:** `delete_issue_relation_activity` records the inverse type on the other item for `implemented_by` / `implements`

**Why:** The other item's feed names the relation from its own side, as `blocked_by` / `blocking` already do

**Edit:** call `record_provenance` right after the "created the issue" row in `create_issue_activity`

**Why:** That row is made with `IssueActivity.objects.create`, outside the bulk insert, so the call after `bulk_create` never sees it

**Edit:** `create_issue_activity` also tracks assignees when the request uses the `assignees` key, and tracks the item's saved assignees when the request names none

**Why:** The v1 API sends `assignees`, and a project default assignee is set without either key, so an item created already assigned got no assignee activity, subscription or notification, and no Needs you push
