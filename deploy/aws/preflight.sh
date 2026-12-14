#!/usr/bin/env bash
# Read-only AWS eligibility and cost preflight for the SkillBridge demo.
#
#   AWS_PROFILE=skillbridge-dev ./deploy/aws/preflight.sh
#
# Performs no writes.  It stops before any resource is created and prints the
# exact provisioning command plus the cost estimate for approval.
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-2}"
STACK_NAME="${STACK_NAME:-skillbridge-demo}"
INSTANCE_TYPE="${INSTANCE_TYPE:-t3.medium}"
DATA_VOLUME_GIB="${DATA_VOLUME_GIB:-30}"
PROJECT_NAME="${PROJECT_NAME:-skillbridge-demo}"
AWS_CLI=(aws --region "$REGION")
if [ -n "${AWS_PROFILE:-}" ]; then
  AWS_CLI=(aws --profile "$AWS_PROFILE" --region "$REGION")
fi

echo "== AWS identity =="
IDENTITY="$("${AWS_CLI[@]}" sts get-caller-identity --query '{Account:Account,Arn:Arn}' --output json)"
echo "$IDENTITY"
ACCOUNT_ID="$(printf '%s' "$IDENTITY" | sed -nE 's/.*"Account": *"([0-9]+)".*/\1/p')"

echo
echo "== Account plan =="
PLAN_JSON="$("${AWS_CLI[@]}" freetier get-account-plan-state --output json)"
echo "$PLAN_JSON"
PLAN_TYPE="$(printf '%s' "$PLAN_JSON" | sed -nE 's/.*"accountPlanType": *"([A-Z]+)".*/\1/p')"
PLAN_STATUS="$(printf '%s' "$PLAN_JSON" | sed -nE 's/.*"accountPlanStatus": *"([A-Z]+)".*/\1/p')"
if [ "$PLAN_STATUS" != "ACTIVE" ]; then
  echo "STOP: the account plan is not ACTIVE." >&2
  exit 1
fi
case "$PLAN_TYPE" in
  FREE) echo "Free plan: no charges apply while credits last; no plan upgrade is required." ;;
  PAID) echo "Paid plan: usage beyond credits is billed at list price." ;;
  *) echo "STOP: unknown account plan type '$PLAN_TYPE'." >&2; exit 1 ;;
esac

echo
echo "== Instance type availability =="
"${AWS_CLI[@]}" ec2 describe-instance-type-offerings \
  --location-type availability-zone \
  --filters "Name=instance-type,Values=$INSTANCE_TYPE" \
  --query 'InstanceTypeOfferings[].{Type:InstanceType,AZ:Location}' --output table

echo
echo "== EC2 on-demand vCPU quota =="
"${AWS_CLI[@]}" service-quotas get-service-quota --service-code ec2 --quota-code L-1216C47A \
  --query 'Quota.{Name:QuotaName,Value:Value}' --output json

echo
echo "== Default VPC and public subnet =="
VPC_ID="$("${AWS_CLI[@]}" ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)"
SUBNET_ID="$("${AWS_CLI[@]}" ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC_ID" Name=default-for-az,Values=true \
  --query 'Subnets[?MapPublicIpOnLaunch==`true`]|[0].SubnetId' --output text)"
echo "VpcId=$VPC_ID SubnetId=$SUBNET_ID"

echo
echo "== Ubuntu 24.04 AMI =="
AMI_ID="$("${AWS_CLI[@]}" ec2 describe-images --owners 099720109477 \
  --filters 'Name=name,Values=ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*' \
  'Name=state,Values=available' 'Name=architecture,Values=x86_64' \
  --query 'reverse(sort_by(Images,&CreationDate))[0].ImageId' --output text)"
echo "AmiId=$AMI_ID"

echo
echo "== CloudFront origin-facing prefix list =="
PREFIX_LIST_ID="$("${AWS_CLI[@]}" ec2 describe-managed-prefix-lists \
  --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
  --query 'PrefixLists[0].PrefixListId' --output text)"
echo "PrefixListId=$PREFIX_LIST_ID"

echo
echo "== Bedrock models in $REGION =="
"${AWS_CLI[@]}" bedrock list-foundation-models \
  --query "modelSummaries[?modelId=='amazon.nova-lite-v1:0'||modelId=='amazon.titan-embed-text-v2:0'].{Model:modelId,Status:modelLifecycle.status}" \
  --output table

echo
echo "== Existing resources =="
if "${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" >/dev/null 2>&1; then
  echo "Stack $STACK_NAME already exists; run deploy/aws/deploy.sh instead of provisioning again."
else
  echo "Stack $STACK_NAME does not exist."
fi
"${AWS_CLI[@]}" ssm get-parameters-by-path --path /skillbridge/demo --recursive \
  --query 'Parameters[].Name' --output text 2>/dev/null | tr '\t' '\n' | sed '/^$/d' | head -n 40 || true

echo
echo "== Monthly cost estimate (list price, 730 hours, running continuously) =="
cat <<'EOF'
  EC2   t3.medium Linux, ap-southeast-2      $0.0528/h  ->  $38.54
  EBS   gp3 50 GiB total (20 root + 30 data) $0.096/GB  ->   $4.80
  EIP   public IPv4 address                  $0.005/h  ->   $3.65
  CloudFront  data transfer + requests       free tier  ->   $0.00 (1 TB + 10M requests/month)
  CloudWatch Logs ingestion (~1 GiB)         $0.67/GB  ->  ~$0.67
  Parameter Store (standard, 15 params)      free       ->   $0.00
  S3 artifacts (<1 GiB)                      $0.025/GB ->  ~$0.03
  Systems Manager                          no charge   ->   $0.00
  ------------------------------------------------------------------
  Estimated infrastructure total                        ~$47.69/month
  Bedrock is usage-based and not included:
    Nova Lite  input $0.000063 / 1K tokens, output $0.000252 / 1K tokens
    Titan Text Embeddings V2 billed per input token (list price ~$0.02 / 1M)
  A short demo (a few hundred analyses) is typically well under $1 of Bedrock.
  Free-plan credits ($99.96 remaining on this account) cover these charges;
  the free plan itself expires 2027-05-11.  Stopping/terminating the stack
  stops all recurring charges except the EBS volume while it exists.
EOF

echo
echo "No resources were created. To provision after explicit approval:"
printf '  AWS_PROFILE=%s bash deploy/aws/provision.sh\n' "${AWS_PROFILE:-skillbridge-dev}"
echo "Then deploy with: bash deploy/aws/deploy.sh"
