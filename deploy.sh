#!/bin/bash
set -euo pipefail

# ─── Configuration (reads from cdk/cdk.json defaults) ───
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
ECR_REPO_NAME="${ECR_REPO_NAME:-voice-assistant-backend}"
ENVIRONMENT="${ENVIRONMENT:-dev}"
PROJECT_NAME="${PROJECT_NAME:-voice-assistant}"
STACK_NAME="${PROJECT_NAME}-${ENVIRONMENT}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}▸${NC} $*"; }
warn()  { echo -e "${YELLOW}▸${NC} $*"; }
error() { echo -e "${RED}✗${NC} $*" >&2; }

usage() {
    cat <<EOF
Usage: ./deploy.sh <command> [options]

Commands:
  bootstrap          Bootstrap CDK in your AWS account/region (first time only)
  synth              Synthesize CloudFormation template (dry run)
  deploy             Build frontend, push container, deploy CDK stack
  rebuild-frontend   Rebuild frontend with auth config and redeploy to S3/CloudFront
  destroy            Tear down the CDK stack
  status             Show stack status and outputs

Options:
  --region      AWS region (default: us-east-1 or \$AWS_DEFAULT_REGION)
  --env         Environment name (default: dev)
  --skip-build  Skip container build during deploy (frontend is always rebuilt)
  --help        Show this help message
EOF
    exit 0
}

# ─── Prerequisite checks ───
check_prerequisites() {
    local missing=()
    command -v aws   >/dev/null 2>&1 || missing+=("aws-cli")
    command -v cdk   >/dev/null 2>&1 || missing+=("aws-cdk (npm install -g aws-cdk)")
    command -v finch >/dev/null 2>&1 || missing+=("finch")
    command -v node  >/dev/null 2>&1 || missing+=("node")
    command -v uv    >/dev/null 2>&1 || missing+=("uv")

    if [ ${#missing[@]} -gt 0 ]; then
        error "Missing prerequisites:"
        for m in "${missing[@]}"; do echo "  - $m"; done
        exit 1
    fi

    if [ -z "${AWS_DEFAULT_REGION:-}" ]; then
        warn "AWS_DEFAULT_REGION not set, using ${REGION}"
        export AWS_DEFAULT_REGION="${REGION}"
    fi
}

# ─── Get AWS account ID ───
get_account_id() {
    aws sts get-caller-identity --query Account --output text 2>/dev/null
}

# ─── Read all frontend env vars from deployed stack ───
load_frontend_env_from_stack() {
    info "Reading config from stack ${STACK_NAME} via CloudFormation..."

    # Verify AWS credentials are valid before proceeding
    if ! aws sts get-caller-identity --no-cli-pager > /dev/null 2>&1; then
        error "AWS credentials are not configured or have expired."
        error "Run: export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_SESSION_TOKEN=..."
        error "Or:  source ./setup_iam.sh --profile voice-assistant"
        exit 1
    fi

    # Verify the stack exists
    if ! aws cloudformation describe-stacks --stack-name "${STACK_NAME}" --region "${REGION}" --no-cli-pager > /dev/null 2>&1; then
        error "Stack '${STACK_NAME}' not found in ${REGION}."
        error "Run './deploy.sh deploy' first to create the stack."
        exit 1
    fi

    REACT_APP_USER_POOL_ID=$(aws cloudformation describe-stacks \
        --stack-name "${STACK_NAME}" \
        --region "${REGION}" \
        --query "Stacks[0].Outputs[?starts_with(OutputKey,'AuthCognitoUserPoolId')].OutputValue" \
        --output text --no-cli-pager) || true

    REACT_APP_USER_POOL_CLIENT_ID=$(aws cloudformation describe-stacks \
        --stack-name "${STACK_NAME}" \
        --region "${REGION}" \
        --query "Stacks[0].Outputs[?starts_with(OutputKey,'AuthCognitoUserPoolClientId')].OutputValue" \
        --output text --no-cli-pager) || true

    REACT_APP_IDENTITY_POOL_ID=$(aws cloudformation describe-stacks \
        --stack-name "${STACK_NAME}" \
        --region "${REGION}" \
        --query "Stacks[0].Outputs[?starts_with(OutputKey,'AuthCognitoIdentityPoolId')].OutputValue" \
        --output text --no-cli-pager) || true

    CLOUDFRONT_DOMAIN=$(aws cloudformation describe-stacks \
        --stack-name "${STACK_NAME}" \
        --region "${REGION}" \
        --query "Stacks[0].Outputs[?starts_with(OutputKey,'FrontendHostingCloudFrontDomainName')].OutputValue" \
        --output text --no-cli-pager) || true

    if [ -z "${REACT_APP_USER_POOL_ID}" ] || [ -z "${REACT_APP_USER_POOL_CLIENT_ID}" ] || [ -z "${REACT_APP_IDENTITY_POOL_ID}" ]; then
        error "Could not read Cognito IDs from stack '${STACK_NAME}' outputs."
        error "Ensure the CDK stack has been deployed with AuthConstruct."
        exit 1
    fi

    # Auto-detect AgentCore endpoint (can be overridden via env var)
    if [ -z "${REACT_APP_AGENTCORE_ENDPOINT:-}" ]; then
        REACT_APP_AGENTCORE_ENDPOINT=$(aws cloudformation describe-stacks \
            --stack-name "${STACK_NAME}" \
            --region "${REGION}" \
            --query "Stacks[0].Outputs[?starts_with(OutputKey,'AgentCoreEndpoint')].OutputValue" \
            --output text --no-cli-pager) || true
        if [ -z "${REACT_APP_AGENTCORE_ENDPOINT}" ]; then
            warn "REACT_APP_AGENTCORE_ENDPOINT not found in stack outputs and not set in environment."
        fi
    fi

    REACT_APP_REGION="${REGION}"

    export REACT_APP_USER_POOL_ID REACT_APP_USER_POOL_CLIENT_ID REACT_APP_IDENTITY_POOL_ID
    export REACT_APP_REGION REACT_APP_AGENTCORE_ENDPOINT

    info "REACT_APP_USER_POOL_ID=${REACT_APP_USER_POOL_ID}"
    info "REACT_APP_USER_POOL_CLIENT_ID=${REACT_APP_USER_POOL_CLIENT_ID}"
    info "REACT_APP_IDENTITY_POOL_ID=${REACT_APP_IDENTITY_POOL_ID}"
    info "REACT_APP_REGION=${REACT_APP_REGION}"
    info "REACT_APP_AGENTCORE_ENDPOINT=${REACT_APP_AGENTCORE_ENDPOINT:-<not set>}"
}

# ─── Build frontend with all env vars and deploy to S3/CloudFront ───
build_and_deploy_frontend() {
    load_frontend_env_from_stack

    info "Building frontend with full configuration..."
    npm run build
    info "Frontend build complete → build/"

    info "Deploying frontend assets to S3..."
    rm -rf cdk/cdk.out
    pip install -q -r cdk/requirements.txt
    (cd cdk && cdk deploy \
        --require-approval never \
        --outputs-file ../cdk-outputs.json)

    # CDK BucketDeployment snapshots build/ at synth time (before env vars).
    # Re-sync the correctly built assets and invalidate CloudFront.
    local bucket_name
    bucket_name=$(aws cloudformation describe-stack-resources \
        --stack-name "${STACK_NAME}" --region "${REGION}" \
        --query 'StackResources[?contains(LogicalResourceId, `FrontendBucket`) && ResourceType==`AWS::S3::Bucket`].PhysicalResourceId | [0]' \
        --output text --no-cli-pager)
    if [ -n "${bucket_name}" ]; then
        info "Re-syncing frontend build to S3 (post-CDK fix)..."
        aws s3 sync build/ "s3://${bucket_name}/" --delete --region "${REGION}"

        local dist_id
        dist_id=$(aws cloudformation describe-stack-resources \
            --stack-name "${STACK_NAME}" --region "${REGION}" \
            --query 'StackResources[?ResourceType==`AWS::CloudFront::Distribution`].PhysicalResourceId' \
            --output text --no-cli-pager)
        if [ -n "${dist_id}" ]; then
            info "Invalidating CloudFront cache..."
            aws cloudfront create-invalidation --distribution-id "${dist_id}" --paths "/*" --no-cli-pager > /dev/null
        fi
    fi

    info "Frontend assets deployed."

    if [ -n "${CLOUDFRONT_DOMAIN:-}" ]; then
        info "Application available at: https://${CLOUDFRONT_DOMAIN}"
    fi
}

# ─── Build and push Docker image to ECR ───
push_container() {
    local account_id
    account_id=$(get_account_id)
    local ecr_uri="${account_id}.dkr.ecr.${REGION}.amazonaws.com/${ECR_REPO_NAME}"

    info "Logging into ECR..."
    aws ecr get-login-password --region "${REGION}" | \
        finch login --username AWS --password-stdin "${account_id}.dkr.ecr.${REGION}.amazonaws.com"

    info "Building Docker image (ARM64 for AgentCore)..."
    finch build --platform linux/arm64 -t "${ECR_REPO_NAME}:latest" .

    info "Tagging and pushing to ${ecr_uri}:latest..."
    finch tag "${ECR_REPO_NAME}:latest" "${ecr_uri}:latest"
    finch push "${ecr_uri}:latest"

    info "Container image pushed successfully"
}

# ─── CDK commands (run from cdk/ directory) ───
cdk_bootstrap() {
    local account_id
    account_id=$(get_account_id)
    info "Bootstrapping CDK in ${account_id}/${REGION}..."
    pip install -q -r cdk/requirements.txt
    (cd cdk && cdk bootstrap "aws://${account_id}/${REGION}")
}

cdk_synth() {
    info "Synthesizing CloudFormation template..."
    pip install -q -r cdk/requirements.txt
    (cd cdk && cdk synth --quiet)
    info "Template synthesized successfully. Run 'deploy' to apply."
}

cdk_deploy() {
    info "Deploying stack ${STACK_NAME} to ${REGION}..."
    pip3 install -q -r cdk/requirements.txt
    (cd cdk && cdk deploy \
        --require-approval broadening \
        --outputs-file ../cdk-outputs.json)
    info "Stack deployed. Outputs saved to cdk-outputs.json"
}

cdk_destroy() {
    warn "This will destroy stack ${STACK_NAME} in ${REGION}"
    (cd cdk && cdk destroy --force)
    info "Stack destroyed"
}

stack_status() {
    info "Stack: ${STACK_NAME} (${REGION})"
    aws cloudformation describe-stacks \
        --stack-name "${STACK_NAME}" \
        --region "${REGION}" \
        --query 'Stacks[0].{Status:StackStatus,Created:CreationTime,Updated:LastUpdatedTime,Outputs:Outputs[*].{Key:OutputKey,Value:OutputValue}}' \
        --output table 2>/dev/null || warn "Stack not found or not yet deployed"
}

# ─── Full deploy pipeline ───
full_deploy() {
    local skip_build=false
    for arg in "$@"; do
        [ "$arg" = "--skip-build" ] && skip_build=true
    done

    check_prerequisites

    if [ "$skip_build" = false ]; then
        # Step 1: Initial frontend build (needed for CDK synthesis — S3 deployment source)
        info "Installing frontend dependencies..."
        npm install --silent
        info "Building frontend (initial build for CDK synthesis)..."
        npm run build
        info "Frontend initial build complete → build/"

        # Step 2: Push container
        push_container
    fi

    # Step 3: Deploy infrastructure (Cognito, CloudFront, AgentCore, etc.)
    cdk_deploy

    # Step 4: Rebuild frontend with real auth config from deployed stack and redeploy
    build_and_deploy_frontend

    echo ""
    info "Deployment complete"
    stack_status
}

# ─── Parse arguments ───
COMMAND="${1:-}"
shift || true

while [ $# -gt 0 ]; do
    case "$1" in
        --region)     REGION="$2"; shift 2 ;;
        --env)        ENVIRONMENT="$2"; STACK_NAME="${PROJECT_NAME}-${ENVIRONMENT}"; shift 2 ;;
        --skip-build) shift ;;  # handled in full_deploy
        --help)       usage ;;
        *)            error "Unknown option: $1"; usage ;;
    esac
done

case "${COMMAND}" in
    bootstrap)          check_prerequisites; cdk_bootstrap ;;
    synth)              check_prerequisites; cdk_synth ;;
    deploy)             full_deploy "$@" ;;
    rebuild-frontend)   check_prerequisites; build_and_deploy_frontend ;;
    destroy)            check_prerequisites; cdk_destroy ;;
    status)             stack_status ;;
    ""|--help)          usage ;;
    *)                  error "Unknown command: ${COMMAND}"; usage ;;
esac
