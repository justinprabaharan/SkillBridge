#!/usr/bin/env bash
# Show demo stack status and public health.
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-2}"
STACK_NAME="${STACK_NAME:-skillbridge-demo}"
AWS_CLI=(aws --region "$REGION")
if [ -n "${AWS_PROFILE:-}" ]; then
  AWS_CLI=(aws --profile "$AWS_PROFILE" --region "$REGION")
fi

SITE_URL="$("${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='SiteURL'].OutputValue" --output text)"
INSTANCE_ID="$("${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue" --output text)"

echo "Site:    $SITE_URL"
echo "Stack:   $("${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query 'Stacks[0].StackStatus' --output text)"
echo "Instance: $("${AWS_CLI[@]}" ssm describe-instance-information \
  --filters "Key=InstanceIds,Values=$INSTANCE_ID" \
  --query 'InstanceInformationList[0].{PingStatus:PingStatus,AgentVersion:AgentVersion,Platform:PlatformName}' \
  --output text 2>/dev/null || echo 'not registered')"

echo -n "health: "
curl -fsS --max-time 10 "$SITE_URL/api/health" || echo FAILED
echo
echo -n "ready:  "
curl -fsS --max-time 10 "$SITE_URL/api/ready" || echo FAILED
echo
