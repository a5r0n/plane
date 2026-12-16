**Edit:** `REDIS_URL` gets the pytest-xdist worker's number as its database

**Why:** Tests clear Redis keys by pattern, so workers sharing a database delete each other's keys

**Edit:** `PASSWORD_HASHERS` is MD5 only

**Why:** Nearly every test creates a user, and the default hasher took about half of the suite's time
