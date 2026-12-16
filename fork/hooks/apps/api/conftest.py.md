**Edit:** our own file: under pytest-xdist, a fixture empties the worker's Redis database before each test

**Why:** Some tests leave keys that later ones trip over (sign-in code attempts for a shared email), and which test comes next on a worker varies; it's at the root because `plane/tests` and `plane/ext/tests` both need it
