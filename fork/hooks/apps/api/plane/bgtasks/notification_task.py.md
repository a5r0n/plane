**Edit:** import `plane.ext.push.enqueue`; call it right after the notification rows are bulk-created in `notifications`

**Why:** Web Push sends from the same events as the inbox; `enqueue` only queues a separate task and never raises (FORK.md, Web Push)
