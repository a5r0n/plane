**Edit:** `type_id` in `IssueSerializer` fields

**Why:** Clients tell epics apart

**Edit:** `description` is read-only in `IssueCommentSerializer`

**Why:** It says who sent the comment, which the foldback list goes by. A request that blanked it got a new one
under its own sender
