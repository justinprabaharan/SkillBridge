# SkillBridge AI AWS demo procedure

> **Status:** these are deployment assets and a procedure, not evidence of a current deployment. No AWS deployment or provisioning was performed for the assignment submission. Account-specific eligibility and cost figures below were recorded while authoring the procedure and must be re-checked with the read-only preflight script before use.

Single EC2 instance running the existing Docker Compose stack, encrypted EBS for
PostgreSQL/Redis, Systems Manager administration, Parameter Store configuration,
CloudWatch logs, and a CloudFront HTTPS hostname. No custom domain, no IAM users,
no static AWS keys.

Prerequisites: AWS CLI v2 signed in with the `skillbridge-dev` profile, Docker
Compose for local image checks, and (for shell access) the Session Manager plugin.
Run everything from the repository root.

Every command below that changes AWS state requires prior approval. Steps 1-2 are
read-only and safe to run at any time.

## 1. Eligibility and cost approval

```bash
AWS_PROFILE=skillbridge-dev bash deploy/aws/preflight.sh
```

Checks the Free plan state and remaining credits, EC2/EBS/CloudFront/SSM support,
instance availability in `ap-southeast-2`, the default VPC and public subnet, the
current Ubuntu 24.04 AMI, the CloudFront origin-facing prefix list, both Bedrock
models, and whether the stack already exists. It prints the monthly list-price
estimate and creates nothing.

Expected on the current account: Free plan, credits remaining, ~**$47.69/month**
infrastructure (EC2 $38.54, EBS $4.80, public IPv4 $3.65, logs ~$0.67, S3 ~$0.03)
plus usage-priced Bedrock. Stop here until that estimate is approved.

## 2. Provision infrastructure and parameters

```bash
AWS_PROFILE=skillbridge-dev bash deploy/aws/provision.sh
```

Creates:
- `/skillbridge/demo/*` parameters. PostgreSQL password, Redis password and the
  CloudFront origin secret are generated locally and stored as `SecureString`;
  the values are never printed or written to a file.
- `skillbridge-demo` CloudFormation stack: Ubuntu 24.04 `t3.medium` instance,
  instance profile, security group (port 80 from the CloudFront prefix list only),
  encrypted 30 GiB gp3 data volume, Elastic IP, CloudWatch log group, private
  artifact bucket, and CloudFront distribution.
- After the stack exists: `SITE_ADDRESS`, `CORS_ORIGINS`, `OIDC_REDIRECT_URI` and
  `OIDC_LOGOUT_REDIRECT_URI` from the CloudFront hostname.

Retrieve the hostname at any time:

```bash
AWS_PROFILE=skillbridge-dev aws cloudformation describe-stacks --stack-name skillbridge-demo \
  --query "Stacks[0].Outputs[?OutputKey=='SiteURL'].OutputValue" --output text
```

The stack is still empty of application containers at this point.

## 3. Register the Cognito callback (manual, after authorization)

Cognito is not modified by these scripts. In the Cognito console for pool
`ap-southeast-2_jlPxH5RSq`, client `3b1b3oits55uhsri8d5eeonvc`, add this exact URL
as both an allowed callback URL and a sign-out URL:

```
https://<distribution-id>.cloudfront.net/
```

Keep the existing `http://127.0.0.1:5173/` entry for local development. The URL
must be HTTPS and include the trailing slash. For Google sign-in, the identity
provider remains `Google` (`OIDC_GOOGLE_IDP`).

## 4. Build and deploy the application

```bash
AWS_PROFILE=skillbridge-dev bash deploy/aws/deploy.sh
```

Packages the repository (excluding `.git`, `.venv`, `node_modules`, `dist`, and
every `.env`), uploads it to the private artifact bucket, and runs the deployment
through Systems Manager. On the instance the script:

1. renders `/opt/skillbridge/.env` from Parameter Store (mode 600),
2. validates the merged Compose configuration,
3. builds the backend and frontend images,
4. runs `alembic upgrade head` in the one-shot `migrate` service,
5. starts the stack with `restart: unless-stopped`,
6. waits for `/api/ready` through Caddy using the origin secret.

Then it checks `https://<distribution>/api/health` and `/api/ready` publicly.
`deploy.sh` is also the upgrade path; rerunning it builds a new release and keeps
the previous one for rollback.

## 5. Verify sign-in and Bedrock

Google sign-in: open `https://<distribution>/`, choose Google, complete the
consent screen, and confirm the app shell loads and an upload succeeds. A reload
should restore the session; sign-out should return to the gate.

Bedrock from the instance role (this invokes a model and incurs a small charge):

```bash
INSTANCE_ID=$(AWS_PROFILE=skillbridge-dev aws cloudformation describe-stacks \
  --stack-name skillbridge-demo --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue" --output text)
AWS_PROFILE=skillbridge-dev aws ssm send-command --document-name AWS-RunShellScript \
  --instance-ids "$INSTANCE_ID" \
  --parameters 'commands=aws bedrock-runtime converse --region ap-southeast-2 --model-id amazon.nova-lite-v1:0 --messages "[{\"role\":\"user\",\"content\":[{\"text\":\"Reply with OK\"}]}]" --query "output.message.content[0].text" --output text'
```

Then run one synthetic resume/job analysis in the application and confirm it
returns a structured result rather than a provider error.

## 6. Operate

```bash
# Public health and instance/agent state
AWS_PROFILE=skillbridge-dev bash deploy/aws/status.sh

# Container logs
AWS_PROFILE=skillbridge-dev aws logs tail /skillbridge/demo --since 30m --follow

# Shell on the instance (no SSH, no key pair)
AWS_PROFILE=skillbridge-dev aws ssm start-session --target "$INSTANCE_ID"

# Manual migration (normally handled by deploy.sh)
AWS_PROFILE=skillbridge-dev aws ssm send-command --document-name AWS-RunShellScript \
  --instance-ids "$INSTANCE_ID" \
  --parameters 'commands=cd /opt/skillbridge/current && docker compose --env-file /opt/skillbridge/.env -f docker-compose.yml -f deploy/docker-compose.aws.yml run --rm migrate'
```

Changing a non-secret value (for example a rate limit) in Parameter Store takes
effect after the next `deploy.sh`, which re-renders the env file.

## 7. Rollback

```bash
AWS_PROFILE=skillbridge-dev bash deploy/aws/rollback.sh
```

Rebuilds and restarts the previous release directory, re-runs migrations and
waits for readiness. Database migrations are forward-only; restore from a
snapshot if a rollback crosses a destructive migration.

## 8. Cleanup and cost shutdown

```bash
# Stops all charges but keeps the stack and data (instance storage still bills).
INSTANCE_ID=$(AWS_PROFILE=skillbridge-dev aws cloudformation describe-stacks \
  --stack-name skillbridge-demo --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue" --output text)
AWS_PROFILE=skillbridge-dev aws ec2 stop-instances --instance-ids "$INSTANCE_ID"

# Permanent deletion of the stack, including the encrypted EBS volume and data.
CONFIRM=yes AWS_PROFILE=skillbridge-dev bash deploy/aws/cleanup.sh
```

Stopping the instance still bills the EBS volumes and the Elastic IP; deleting
the stack removes everything. The Cognito callback entry added in step 3 is not
removed automatically.
