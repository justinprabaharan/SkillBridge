#!/usr/bin/env bash
# Build and (re)start the SkillBridge stack on the EC2 instance.
#
#   deploy/aws/on-instance-deploy.sh /opt/skillbridge/releases/<timestamp>
#
# Runs migrations in the one-shot migrate service before the API starts, keeps
# the previous release for rollback, and verifies local readiness through the
# Caddy origin (which requires the CloudFront origin secret).
set -euo pipefail

RELEASE_DIR="${1:?release directory required}"
APP_DIR=/opt/skillbridge
ENV_FILE="$APP_DIR/.env"
REGION="${AWS_REGION:-ap-southeast-2}"

umask 077
cd "$RELEASE_DIR"

"$RELEASE_DIR/deploy/aws/render-env.sh" "$ENV_FILE"

COMPOSE=(docker compose --project-directory "$RELEASE_DIR" --env-file "$ENV_FILE"
  -f "$RELEASE_DIR/docker-compose.yml"
  -f "$RELEASE_DIR/deploy/docker-compose.aws.yml")

# Fail fast on an invalid merge (for example a missing required variable).
"${COMPOSE[@]}" config -q

echo "== Building images =="
"${COMPOSE[@]}" build

echo "== Applying database migrations =="
"${COMPOSE[@]}" run --rm migrate

echo "== Starting services =="
"${COMPOSE[@]}" up -d --remove-orphans

ln -sfn "$RELEASE_DIR" "$APP_DIR/current"
# Keep the current and previous releases for rollback.
ls -1dt "$APP_DIR"/releases/*/ 2>/dev/null | tail -n +4 | xargs -r rm -rf

echo "== Waiting for readiness =="
ORIGIN_SECRET="$(sed -nE 's/^ORIGIN_VERIFY_SECRET=(.*)$/\1/p' "$ENV_FILE")"
READY=0
for _ in $(seq 1 60); do
  if curl -fsS --max-time 5 -H "X-Origin-Verify: $ORIGIN_SECRET" \
    http://127.0.0.1/api/ready >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 5
done
"${COMPOSE[@]}" ps
if [ "$READY" -ne 1 ]; then
  echo "API did not become ready; recent backend logs:" >&2
  "${COMPOSE[@]}" logs --tail 100 backend >&2 || true
  exit 1
fi
echo "Deployed $RELEASE_DIR"
