#!/usr/bin/env bash
# Provision the SkillBridge AWS demo stack and its application parameters.
#
# Only run this after explicit approval of the cost estimate from
# deploy/aws/preflight.sh.  It creates billable resources.
#
#   AWS_PROFILE=skillbridge-dev ./deploy/aws/provision.sh
#
# Secrets are generated locally, stored as SSM SecureString parameters and
# never written to disk.  No secret is placed in CloudFormation parameters
# beyond the origin-verification value, which is declared NoEcho.
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-2}"
STACK_NAME="${STACK_NAME:-skillbridge-demo}"
PROJECT_NAME="${PROJECT_NAME:-skillbridge-demo}"
INSTANCE_TYPE="${INSTANCE_TYPE:-t3.medium}"
DATA_VOLUME_GIB="${DATA_VOLUME_GIB:-30}"
PARAMETER_PATH="${PARAMETER_PATH:-/skillbridge/demo}"
LOG_GROUP_NAME="${LOG_GROUP_NAME:-/skillbridge/demo}"
TEMPLATE="$(cd "$(dirname "$0")" && pwd)/skillbridge-demo.yaml"

OIDC_ISSUER="${OIDC_ISSUER:-https://cognito-idp.ap-southeast-2.amazonaws.com/ap-southeast-2_jlPxH5RSq}"
OIDC_CLIENT_ID="${OIDC_CLIENT_ID:-3b1b3oits55uhsri8d5eeonvc}"
OIDC_JWKS_URI="${OIDC_JWKS_URI:-$OIDC_ISSUER/.well-known/jwks.json}"
COGNITO_DOMAIN="${COGNITO_DOMAIN:-https://ap-southeast-2jlpxh5rsq.auth.ap-southeast-2.amazoncognito.com}"
BEDROCK_MODEL_ID="${BEDROCK_MODEL_ID:-amazon.nova-lite-v1:0}"
EMBEDDING_MODEL_ID="${EMBEDDING_MODEL_ID:-amazon.titan-embed-text-v2:0}"

AWS_CLI=(aws --region "$REGION")
if [ -n "${AWS_PROFILE:-}" ]; then
  AWS_CLI=(aws --profile "$AWS_PROFILE" --region "$REGION")
fi

if ! command -v openssl >/dev/null 2>&1; then
  echo "openssl is required to generate deployment secrets." >&2
  exit 1
fi

echo "== Preconditions =="
PLAN_STATUS="$("${AWS_CLI[@]}" freetier get-account-plan-state --query 'accountPlanStatus' --output text)"
if [ "$PLAN_STATUS" != "ACTIVE" ]; then
  echo "STOP: account plan is not active." >&2
  exit 1
fi
if "${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" >/dev/null 2>&1; then
  echo "STOP: stack $STACK_NAME already exists. Use deploy/aws/deploy.sh." >&2
  exit 1
fi

VPC_ID="${VPC_ID:-$("${AWS_CLI[@]}" ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)}"
SUBNET_ID="${SUBNET_ID:-$("${AWS_CLI[@]}" ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC_ID" Name=default-for-az,Values=true --query 'Subnets[?MapPublicIpOnLaunch==`true`]|[0].SubnetId' --output text)}"
AMI_ID="${AMI_ID:-$("${AWS_CLI[@]}" ec2 describe-images --owners 099720109477 \
  --filters 'Name=name,Values=ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*' \
  'Name=state,Values=available' 'Name=architecture,Values=x86_64' \
  --query 'reverse(sort_by(Images,&CreationDate))[0].ImageId' --output text)}"
PREFIX_LIST_ID="${PREFIX_LIST_ID:-$("${AWS_CLI[@]}" ec2 describe-managed-prefix-lists \
  --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
  --query 'PrefixLists[0].PrefixListId' --output text)}"

for value in "$VPC_ID" "$SUBNET_ID" "$AMI_ID" "$PREFIX_LIST_ID"; do
  if [ -z "$value" ] || [ "$value" = "None" ]; then
    echo "STOP: could not resolve VPC, subnet, AMI or CloudFront prefix list." >&2
    exit 1
  fi
done
echo "VpcId=$VPC_ID SubnetId=$SUBNET_ID AmiId=$AMI_ID PrefixListId=$PREFIX_LIST_ID"

# URL-safe, high-entropy values so they can be embedded in DATABASE_URL,
# REDIS_URL and the Caddy header without escaping.
POSTGRES_PASSWORD="$(openssl rand -hex 24)"
REDIS_PASSWORD="$(openssl rand -hex 24)"
ORIGIN_SECRET="$(openssl rand -hex 32)"

put_parameter() {
  local name="$1" value="$2" type="$3"
  "${AWS_CLI[@]}" ssm put-parameter --name "$PARAMETER_PATH/$name" --value "$value" \
    --type "$type" --overwrite >/dev/null
}

echo
echo "== Application parameters =="
put_parameter POSTGRES_DB skillbridge String
put_parameter POSTGRES_USER skillbridge String
put_parameter POSTGRES_PASSWORD "$POSTGRES_PASSWORD" SecureString
put_parameter REDIS_PASSWORD "$REDIS_PASSWORD" SecureString
put_parameter ORIGIN_VERIFY_SECRET "$ORIGIN_SECRET" SecureString
put_parameter LOG_GROUP_NAME "$LOG_GROUP_NAME" String
put_parameter AWS_REGION "$REGION" String
put_parameter LLM_PROVIDER bedrock String
put_parameter BEDROCK_MODEL_ID "$BEDROCK_MODEL_ID" String
put_parameter BEDROCK_MAX_OUTPUT_TOKENS 1024 String
put_parameter EMBEDDING_MODEL_ID "$EMBEDDING_MODEL_ID" String
put_parameter EMBEDDING_DIMENSIONS 1024 String
put_parameter EMBEDDING_LIVE_EXECUTION_ENABLED true String
put_parameter RETRIEVAL_MODE hybrid String
put_parameter DOCUMENT_STORE postgres String
put_parameter OIDC_PROVIDER cognito String
put_parameter OIDC_ISSUER "$OIDC_ISSUER" String
put_parameter OIDC_CLIENT_ID "$OIDC_CLIENT_ID" String
put_parameter OIDC_JWKS_URI "$OIDC_JWKS_URI" String
put_parameter COGNITO_DOMAIN "$COGNITO_DOMAIN" String
put_parameter OIDC_SCOPE "openid profile email" String
put_parameter OIDC_GOOGLE_IDP Google String
put_parameter DOCKER_SUBNET 172.28.0.0/16 String
put_parameter TRUSTED_PROXY_IPS 172.28.0.0/16 String
put_parameter MAX_UPLOAD_SIZE_MB 10 String
put_parameter MAX_REQUEST_SIZE_MB 12 String
put_parameter RATE_LIMIT_UPLOAD_PER_MINUTE 10 String
put_parameter RATE_LIMIT_ANALYSIS_PER_MINUTE 10 String
put_parameter RATE_LIMIT_CHAT_PER_MINUTE 30 String
put_parameter RATE_LIMIT_ANONYMOUS_PER_MINUTE 60 String
put_parameter WEB_CONCURRENCY 2 String
echo "Stored parameters under $PARAMETER_PATH (secret values not printed)."

echo
echo "== CloudFormation stack =="
"${AWS_CLI[@]}" cloudformation deploy \
  --template-file "$TEMPLATE" \
  --stack-name "$STACK_NAME" \
  --capabilities CAPABILITY_IAM \
  --no-fail-on-empty-changeset \
  --parameter-overrides \
    "ProjectName=$PROJECT_NAME" \
    "InstanceType=$INSTANCE_TYPE" \
    "AmiId=$AMI_ID" \
    "VpcId=$VPC_ID" \
    "SubnetId=$SUBNET_ID" \
    "DataVolumeSizeGiB=$DATA_VOLUME_GIB" \
    "OriginSecret=$ORIGIN_SECRET" \
    "CloudFrontOriginPrefixListId=$PREFIX_LIST_ID" \
    "BedrockModelId=$BEDROCK_MODEL_ID" \
    "EmbeddingModelId=$EMBEDDING_MODEL_ID" \
    "LogRetentionDays=14" >/dev/null

SITE_URL="$("${AWS_CLI[@]}" cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?OutputKey=='SiteURL'].OutputValue" --output text)"
if [ -z "$SITE_URL" ] || [ "$SITE_URL" = "None" ]; then
  echo "STOP: SiteURL stack output was not available." >&2
  exit 1
fi

put_parameter SITE_ADDRESS "$SITE_URL" String
put_parameter CORS_ORIGINS "$SITE_URL" String
put_parameter OIDC_REDIRECT_URI "$SITE_URL/" String
put_parameter OIDC_LOGOUT_REDIRECT_URI "$SITE_URL/" String

echo
echo "Provisioned. Public URL: $SITE_URL"
echo "Next (manual, after approval): register this exact callback/sign-out URL in Cognito:"
echo "  $SITE_URL/"
echo "Then deploy with: bash deploy/aws/deploy.sh"
