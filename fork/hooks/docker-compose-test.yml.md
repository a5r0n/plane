**Edit:** `API_KEY_RATE_LIMIT: "100000/minute"` in the `api-tests` service's `environment:`

**Why:** Every `api_key_client` test shares one key and throttle bucket, so the default limit fails them by timing; set here so local runs and CI match

**Edit:** `api-tests` builds from `Dockerfile.api`, not `Dockerfile.dev`

**Why:** It's a fifth of the size and builds in seconds, because CI already caches it for the E2E job, so the test jobs needn't build their own

**Edit:** `api-tests` runs `pytest -n logical --maxprocesses 8` by default

**Why:** The full suite takes about half the time or less in parallel; a command given to `run` still replaces it, so subsets stay serial
