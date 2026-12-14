#!/usr/bin/env bash
# Package the repository and deploy it to the running demo instance.
#
#   AWS_PROFILE=skillbridge-dev ./deploy/aws/deploy.sh
#
# Secrets are never packaged: .env files are excluded from the tarball and the
# instance renders its env file from Parameter Store.
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-2}"
STACK_NAME="${STACK_NAME:-skillbridge-demo}"
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

AWS_CLI=(aws --region "$REGION")
if [ -n "${AWS_PROFILE:-}" ]; then
  AWS_CLI=(aws --profile "$AWS_PROFILE" --region "$REGION")
fi

output() {
  "${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}

BUCKET="$(output ArtifactsBucket)"
INSTANCE_ID="$(output InstanceId)"
SITE_URL="$(output SiteURL)"
if [ -z "$BUCKET" ] || [ -z "$INSTANCE_ID" ] || [ -z "$SITE_URL" ]; then
  echo "STOP: stack $STACK_NAME outputs are unavailable. Run provision.sh first." >&2
  exit 1
fi

echo "== Packaging source =="
TARBALL="$(mktemp -t skillbridge-source-XXXXXX.tar.gz)"
trap 'rm -f "$TARBALL"' EXIT
(
  cd "$REPO_ROOT"
  tar -czf "$TARBALL" \
    --exclude='./.git' \
    --exclude='./.venv' \
    --exclude='./node_modules' \
    --exclude='*/node_modules' \
    --exclude='./frontend/dist' \
    --exclude='./.freebuff' \
    --exclude='./.env' \
    --exclude='./deploy/.env' \
    --exclude='./backend/.env' \
    --exclude='./frontend/.env' \
    --exclude='./deploy/.env' \
    --exclude='*.pyc' \
    .
)
KEY="deploy/source-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
echo "Uploading s3://$BUCKET/$KEY"
"${AWS_CLI[@]}" s3 cp "$TARBALL" "s3://$BUCKET/$KEY" --only-show-errors
"${AWS_CLI[@]}" s3 cp "$REPO_ROOT/deploy/aws/remote-deploy.sh" "s3://$BUCKET/deploy/remote-deploy.sh" --only-show-errors

echo "== Starting remote deployment =="
COMMAND_ID="$("${AWS_CLI[@]}" ssm send-command \
  --document-name AWS-RunShellScript \
  --instance-ids "$INSTANCE_ID" \
  --timeout-seconds 3600 \
  --comment "SkillBridge deploy $KEY" \
  --parameters "commands=aws s3 cp s3://$BUCKET/deploy/remote-deploy.sh /tmp/remote-deploy.sh --region $REGION --only-show-errors && bash /tmp/remote-deploy.sh $BUCKET $KEY" \
  --query 'Command.CommandId' --output text)"
echo "CommandId=$COMMAND_ID"

STATUS=Pending
for _ in $(seq 1 240); do
  STATUS="$("${AWS_CLI[@]}" ssm get-command-invocation --command-id "$COMMAND_ID" \
    --instance-id "$INSTANCE_ID" --query 'Status' --output text 2>/dev/null || echo Pending)"
  case "$STATUS" in
    Success|Failed|Cancelled|TimedOut) break ;;
  esac
  sleep 15
done

"${AWS_CLI[@]}" ssm get-command-invocation --command-id "$COMMAND_ID" --instance-id "$INSTANCE_ID" \
  --query '{Status:Status,Output:StandardOutputContent,Error:StandardErrorContent}' --output json |
  sed -n '1,240p'

if [ "$STATUS" != "Success" ]; then
  echo "STOP: remote deployment finished with status $STATUS." >&2
  exit 1
fi

echo "== Public health checks =="
for attempt in $(seq 1 12); do
  if curl -fsS --max-time 10 "$SITE_URL/api/health" >/dev/null && \
    curl -fsS --max-time 10 "$SITE_URL/api/ready" >/dev/null; then
    echo "health: ok"
    echo "ready:  ok"
    echo "site:   $SITE_URL"
    exit 0
  fi
  sleep 10
done

echo "STOP: $SITE_URL did not pass /api/health and /api/ready." >&2
echo "Check logs with: aws logs tail /skillbridge/demo --since 15m --follow" >&2
exit 1
