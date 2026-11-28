**Edit:** `plane.ext` in `INSTALLED_APPS`

**Why:** Registers our app

**Edit:** `plane.ext.github.views.WebhookBodyCap` in `MIDDLEWARE`, just before `RequestBodySizeLimitMiddleware`

**Why:** The GitHub webhook takes bodies up to 25 MB; the app-wide `FILE_SIZE_LIMIT` (5 MB) would answer 413 first
