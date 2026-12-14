#!/usr/bin/env bash
# Delete the demo stack and its application parameters to stop all charges.
#
#   CONFIRM=yes AWS_PROFILE=skillbridge-dev ./deploy/aws/cleanup.sh
#
# The stack-owned EBS volume and its PostgreSQL data are deleted.  Take a
# snapshot first if the data matters.
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-2}"
STACK_NAME="${STACK_NAME:-skillbridge-demo}"
PARAMETER_PATH="${PARAMETER_PATH:-/skillbridge/demo}"
AWS_CLI=(aws --region "$REGION")
if [ -n "${AWS_PROFILE:-}" ]; then
  AWS_CLI=(aws --profile "$AWS_PROFILE" --region "$REGION")
fi

if [ "${CONFIRM:-}" != "yes" ]; then
  echo "Refusing to delete $STACK_NAME without CONFIRM=yes." >&2
  echo "This removes the EC2 instance, encrypted EBS volume (all database data)," >&2
  echo "CloudFront distribution, logs and parameters. Take a snapshot first." >&2
  exit 1
fi

echo "== Deleting stack $STACK_NAME =="
"${AWS_CLI[@]}" cloudformation delete-stack --stack-name "$STACK_NAME"
"${AWS_CLI[@]}" cloudformation wait stack-delete-complete --stack-name "$STACK_NAME"
echo "Stack deleted."

if [ "${KEEP_PARAMETERS:-}" != "1" ]; then
  echo "== Deleting parameters under $PARAMETER_PATH =="
  NAMES="$("${AWS_CLI[@]}" ssm get-parameters-by-path --path "$PARAMETER_PATH" --recursive \
    --query 'Parameters[].Name' --output text 2>/dev/null || true)"
  for name in $NAMES; do
    "${AWS_CLI[@]}" ssm delete-parameter --name "$name" >/dev/null
    echo "deleted $name"
  done
fi

echo "Cleanup complete. Verify no remaining EC2 instances, EBS volumes, Elastic IPs or"
echo "CloudFront distributions are billing with: aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=skillbridge-demo"
