#!/bin/bash
# Prints run=true when the checked-out merge commit changes anything the API tests depend on, else run=false.
# Any git error fails the step, so a broken check can't skip the tests.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

# --no-renames lists a moved file under its old path too
files=$(git diff --no-renames --name-only "${1:-HEAD^1}" HEAD)

# git quotes a path that holds a non-ASCII character, a quote or a backslash
if [ -z "$files" ] || grep -qE '^"?(apps/api/|docker-compose-test\.yml$|\.github/workflows/squadron-tests\.yml$|fork/api-changed\.sh$)' <<<"$files"; then
  echo "run=true"
else
  echo "run=false"
fi
