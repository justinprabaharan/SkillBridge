#!/usr/bin/env bash
# Runs on the EC2 instance.  Downloads the uploaded source release, extracts it
# and hands off to on-instance-deploy.sh.  Invoked through Systems Manager.
set -euo pipefail

BUCKET="${1:?source bucket required}"
KEY="${2:?source key required}"
REGION="${AWS_REGION:-ap-southeast-2}"
APP_DIR=/opt/skillbridge
RELEASE_DIR="$APP_DIR/releases/$(date -u +%Y%m%dT%H%M%SZ)"

umask 077
mkdir -p "$RELEASE_DIR"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

aws s3 cp "s3://$BUCKET/$KEY" "$TMP_DIR/source.tar.gz" --region "$REGION" --only-show-errors
tar -xzf "$TMP_DIR/source.tar.gz" -C "$RELEASE_DIR"

exec bash "$RELEASE_DIR/deploy/aws/on-instance-deploy.sh" "$RELEASE_DIR"
