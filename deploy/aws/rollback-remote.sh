#!/usr/bin/env bash
# Roll back to the previous release directory on the EC2 instance and rebuild.
# Invoked through Systems Manager by deploy/aws/rollback.sh.
set -euo pipefail

APP_DIR=/opt/skillbridge
CURRENT="$(readlink -f "$APP_DIR/current")"

for candidate in $(ls -1dt "$APP_DIR"/releases/*/ 2>/dev/null); do
  candidate="$(readlink -f "$candidate")"
  if [ "$candidate" != "$CURRENT" ] && [ -f "$candidate/docker-compose.yml" ]; then
    echo "Rolling back to $candidate"
    exec bash "$candidate/deploy/aws/on-instance-deploy.sh" "$candidate"
  fi
done

echo "No previous release is available for rollback." >&2
exit 1
