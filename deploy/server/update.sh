#!/bin/sh
# Installs a new version when there is one, and goes back to the last one if it doesn't start.
# Runs in the updater container. `sh /deploy/update.sh now` checks once, without waiting for the agent.
set -u
EVERY=300        # seconds between checks
LONGEST_WAIT=144 # checks to wait for a running job (12 hours), because one can sit waiting for an answer
PYTHON=/app/.venv/bin/python
export TOOLBOX_IMAGE # from compose.yaml, which passes it to the version being started
GOOD=toolbox:good # the last version that started. Docker can lose an image that has no name
bad=""
waited=0

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }
compose() { docker compose --project-directory /deploy -f /deploy/compose.yaml "$@"; }
start() { compose up -d --no-deps --pull never --wait --wait-timeout 180 toolbox >/dev/null 2>&1; }

check() {
  if [ -n "${GITHUB_PACKAGES_TOKEN:-}" ]; then
    echo "$GITHUB_PACKAGES_TOKEN" | docker login ghcr.io -u "$GITHUB_USER" --password-stdin >/dev/null 2>&1 ||
      { log "GitHub refused the token. Check GITHUB_USER and GITHUB_PACKAGES_TOKEN."; return 1; }
  fi
  container=$(compose ps -aq toolbox)
  # Toolbox may have been started by hand. Name its version before the pull takes the name away.
  if [ -n "$container" ] && ! docker image inspect "$GOOD" >/dev/null 2>&1; then
    docker tag "$(docker inspect -f '{{.Image}}' "$container")" "$GOOD"
  fi
  docker pull -q "$TOOLBOX_IMAGE" >/dev/null || { log "Couldn't check for a new version."; return 1; }
  new=$(docker image inspect -f '{{.Id}}' "$TOOLBOX_IMAGE") || return 1
  if [ -z "$container" ]; then
    log "Starting Toolbox for the first time."
    start || { log "Toolbox didn't start. See: docker compose logs toolbox"; return 1; }
    docker tag "$TOOLBOX_IMAGE" "$GOOD"
    log "Toolbox is running."
    return 0
  fi
  old=$(docker inspect -f '{{.Image}}' "$container")
  [ "$new" = "$old" ] && return 0
  [ "$new" = "$bad" ] && return 1

  if [ "${1:-}" != now ] && [ "$waited" -lt "$LONGEST_WAIT" ] &&
    docker exec "$container" "$PYTHON" -m toolbox.health idle 2>&1 | grep -q "The agent is working"; then
    waited=$((waited + 1))
    log "A new version is ready. Waiting for the agent to finish its job."
    return 0
  fi
  waited=0

  log "Installing the new version."
  if start; then
    docker tag "$TOOLBOX_IMAGE" "$GOOD"
    docker rmi "$old" >/dev/null 2>&1 # free its space; it may already be gone
    log "The new version is running."
    return 0
  fi
  bad=$new
  log "The new version didn't start. Its last messages:"
  docker logs --tail 20 "$(compose ps -aq toolbox)" 2>&1 | sed 's/^/  /'
  if TOOLBOX_IMAGE=$GOOD start; then
    log "Went back to the previous version. A newer one will be tried when it's published."
  else
    log "The previous version didn't start either. See: docker compose logs toolbox"
  fi
  return 1
}

if [ "${1:-}" = now ]; then
  check now
  exit
fi
trap 'exit 0' TERM INT
log "Checking for new versions every $((EVERY / 60)) minutes."
while true; do
  check
  sleep "$EVERY" &
  wait $!
done
