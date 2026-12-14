#!/usr/bin/env bash
# Rebuild and restart the previous release kept on the instance.
#
#   AWS_PROFILE=skillbridge-dev ./deploy/aws/rollback.sh
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-2}"
STACK_NAME="${STACK_NAME:-skillbridge-demo}"
AWS_CLI=(aws --region "$REGION")
if [ -n "${AWS_PROFILE:-}" ]; then
  AWS_CLI=(aws --profile "$AWS_PROFILE" --region "$REGION")
fi

INSTANCE_ID="$("${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue" --output text)"
SITE_URL="$("${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='SiteURL'].OutputValue" --output text)"

COMMAND_ID="$("${AWS_CLI[@]}" ssm send-command \
  --document-name AWS-RunShellScript \
  --instance-ids "$INSTANCE_ID" \
  --timeout-seconds 3600 \
  --comment "SkillBridge rollback" \
  --parameters 'commands=bash /opt/skillbridge/current/deploy/aws/rollback-remote.sh' \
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
  sed -n '1,200p'

[ "$STATUS" = "Success" ] || exit 1
curl -fsS --max-time 10 "$SITE_URL/api/ready" && echo
