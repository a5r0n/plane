**Edit:** `API_KEY_RATE_LIMIT: "100000/minute"` in the `api-tests` service's `environment:`

**Why:** Every `api_key_client` test shares one key and throttle bucket, so the default limit fails them by timing; set here so local runs and CI match
