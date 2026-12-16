**Edit:** under pytest-xdist, `REDIS_URL` gets a database of the worker's own, from 1 up

**Why:** Tests clear Redis keys by pattern, so workers sharing a database delete each other's keys; `conftest.py` empties a worker's database before each test, so it must never be 0, the one a dev stack uses

**Edit:** `PASSWORD_HASHERS` is MD5 only

**Why:** Nearly every test creates a user, and the default hasher took about half of the suite's time
