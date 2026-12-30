#!/bin/bash
# The throwaway Plane that look opens. look.config.ts runs `stack.sh build`, then `stack.sh up` until TERM.
# A stack is named plane-look-<pid of the look process that owns it>-<port>.
set -euo pipefail
cd "$(dirname "$0")/../.."
export DOCKER_CONTEXT=default # this machine's own, whatever context is active

stacks() {
  {
    docker ps -a --format '{{.Label "com.docker.compose.project"}}'
    docker network ls --format '{{.Label "com.docker.compose.project"}}'
    docker images --format '{{.Tag}}' 'plane-look/*'
  } | grep -E '^plane-look-[0-9]+-[0-9]+$' | sort -u || true
}

remove() {
  # compose leaves the container of a `run` behind
  docker ps -aq --filter "label=com.docker.compose.project=$1" | xargs -r docker rm -fv
  # from /, so that compose goes by the name alone and reads no compose file
  (cd / && docker compose -p "$1" down -v -t 0 --remove-orphans)
  docker images --format '{{.Repository}}:{{.Tag}}' 'plane-look/*' | { grep ":$1\$" || true; } | xargs -r docker rmi
  rm -rf "/tmp/${1:?}"
}

# Outlives a killed run: once look or the `up` below is gone, ends what is left of `up` and removes the stack.
if [ "$1" = watch ]; then
  name=$2 look=$3 up=$4 group=$5
  while kill -0 "$look" 2>/dev/null && kill -0 "$up" 2>/dev/null; do sleep 1; done
  kill -KILL -- "-$group" 2>/dev/null || true
  remove "$name" || true
  sleep 3 # Docker may still have been creating a container
  remove "$name"
  exit
fi

name=$LOOK_STACK
look=$(cut -d- -f3 <<<"$name")
export LOOK_DIR=/tmp/$name COMPOSE_PROJECT_NAME=$name
export COMPOSE_FILE=docker-compose-e2e.yml:tests/look/compose.yml
export E2E_BACKEND_IMAGE=plane-look/backend:$name E2E_LIVE_IMAGE=plane-look/live:$name E2E_WEB_IMAGE=plane-look/web:$name
export E2E_API_PORT=0 E2E_LIVE_PORT=0 # any free one; look uses only the web app's

case "$1" in
  build)
    for stale in $(stacks); do
      kill -0 "$(cut -d- -f3 <<<"$stale")" 2>/dev/null || remove "$stale" || true
    done
    docker compose build migrator live web
    ;;

  up)
    group=$(ps -o pgid= $$ | tr -d ' ')
    setsid tests/look/stack.sh watch "$name" "$look" $$ "$group" </dev/null >/dev/null 2>&1 &
    watcher=$!
    trap 'remove "$name" >/dev/null 2>&1; kill "$watcher"' EXIT
    trap 'exit 0' TERM INT

    # Migrating an empty database takes minutes, loading its dump seconds.
    of=$(find docker-compose-e2e.yml apps/api/requirements apps/api/plane -path '*/migrations/*.py' -o -name '*.txt' -o -name '*.yml' |
      sort | xargs sha256sum | sha256sum | cut -c1-16)
    dump=tests/look/look-out/.stack/$of.sql
    mkdir -p "$LOOK_DIR/config" "$(dirname "$dump")"
    if [ -f "$dump" ]; then cp "$dump" "$LOOK_DIR/plane.sql"; else : >"$LOOK_DIR/plane.sql"; fi

    start() {
      if [ ! -f "$dump" ]; then
        docker compose run --rm -T migrator
        docker compose exec -T db pg_dump -U plane plane >"$LOOK_DIR/new.sql"
        rm -f "$(dirname "$dump")"/*.sql
        mv "$LOOK_DIR/new.sql" "$dump"
      fi
      docker compose up -d --no-build --wait proxy live
    }
    # look reports all of the app's stderr as errors, so only a failed start prints
    start >"$LOOK_DIR/up.log" 2>&1 || {
      tail -n 30 "$LOOK_DIR/up.log" >&2
      exit 1
    }
    wait "$watcher"
    ;;
esac
