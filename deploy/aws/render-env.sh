#!/usr/bin/env bash
# Render /opt/skillbridge/.env from Parameter Store.  Runs on the instance.
#
#   deploy/aws/render-env.sh [output-file]
#
# SecureString values are decrypted with the instance role.  The file is
# readable only by root and is never written to the repository or an image.
set -euo pipefail

OUT="${1:-/opt/skillbridge/.env}"
REGION="${AWS_REGION:-ap-southeast-2}"
PARAMETER_PATH="${PARAMETER_PATH:-/skillbridge/demo}"

umask 077
TMP_FILE="$(mktemp)"
trap 'rm -f "$TMP_FILE"' EXIT

aws ssm get-parameters-by-path \
  --path "$PARAMETER_PATH" \
  --recursive \
  --with-decryption \
  --region "$REGION" \
  --query 'Parameters[].[Name,Value]' \
  --output text |
while IFS=$'\t' read -r name value; do
  [ -n "$name" ] || continue
  key="${name##*/}"
  if ! printf '%s' "$key" | grep -Eq '^[A-Z0-9_]+$'; then
    echo "skipping parameter with an unsupported name: $name" >&2
    continue
  fi
  printf '%s=%s\n' "$key" "$value"
done >"$TMP_FILE"

for required in POSTGRES_PASSWORD REDIS_PASSWORD ORIGIN_VERIFY_SECRET \
  OIDC_ISSUER OIDC_CLIENT_ID OIDC_JWKS_URI CORS_ORIGINS SITE_ADDRESS LOG_GROUP_NAME; do
  if ! grep -q "^${required}=" "$TMP_FILE"; then
    echo "missing required parameter: $PARAMETER_PATH/$required" >&2
    exit 1
  fi
done

chmod 600 "$TMP_FILE"
mv "$TMP_FILE" "$OUT"
echo "wrote $OUT with $(wc -l <"$OUT" | tr -d ' ') variables (values not printed)"
