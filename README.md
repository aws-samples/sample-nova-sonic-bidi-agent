# AWS Voice Assistant with Amazon Nova Sonic & Bedrock AgentCore

[![License: MIT-0](https://img.shields.io/badge/License-MIT--0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-brightgreen.svg)](https://www.python.org/downloads/)
[![Node.js 16+](https://img.shields.io/badge/Node.js-16%2B-green.svg)](https://nodejs.org/)

Build a real-time voice AI assistant that manages AWS infrastructure using natural speech. This sample demonstrates how to combine **Amazon Nova Sonic** for bidirectional streaming speech with **AWS Bedrock AgentCore** for serverless deployment — enabling hands-free management of EC2 instances, Systems Manager operations, and AWS Backup jobs through conversational voice commands.

> **Talk to your cloud.** Ask "What EC2 instances are running?" or "Start a backup of my database" and get instant spoken responses — no typing required.

> ⚠️ **Sample code disclaimer.** This repository is an educational sample intended to demonstrate Nova Sonic bidirectional streaming with Bedrock AgentCore. It is **not production-ready** as-is. Before any production use, review and address the items in [Security Considerations](#security-considerations) and perform your own security review against your organization's requirements.

---

## Features

- 🎙️ **Real-time bidirectional voice** — Full-duplex speech powered by Amazon Nova Sonic; speak and listen simultaneously with no turn-taking delays
- 🧠 **Single-stream AI pipeline** — Speech-to-text, reasoning, tool execution, and text-to-speech all happen in one unified Nova Sonic stream
- ☁️ **Serverless deployment** — Runs on AWS Bedrock AgentCore with automatic scaling, no servers to manage
- 🔐 **Cognito authentication** — Amazon Cognito authentication with SigV4-presigned WebSocket connections
- 🛡️ **Safety-first design** — Dangerous operations (stop/terminate instances) require explicit voice consent before execution
- 📊 **Observability built in** — CloudWatch dashboards and alarms for monitoring agent health
- 🏗️ **Infrastructure as Code** — Full AWS CDK stack for one-command deployment

---

## Architecture

```
Browser (React + Cloudscape UI)
  ↕ WebSocket (SigV4 authenticated)
AgentCore Runtime (FastAPI on port 8080)
  ↕ BidiAgent (Nova Sonic bidirectional stream)
  ↕ use_aws tool
AWS APIs (EC2, SSM, Backup)
```

A single `BidiAgent` handles the full pipeline — speech-to-text, reasoning, tool execution, and text-to-speech — in one bidirectional Nova Sonic stream. No multi-agent routing or orchestration complexity.

### Components

| Component | Description |
|-----------|-------------|
| **FastAPI Server** | `/ws` WebSocket endpoint + `/ping` health check on port 8080 |
| **BidiAgent** | Strands `BidiAgent` with `BidiNovaSonicModel` for the voice pipeline |
| **WebSocket I/O** | `WebSocketBidiInput` / `WebSocketBidiOutput` bridge browser ↔ BidiAgent |
| **use_aws Tool** | Strands tool for executing AWS CLI API calls |
| **React Frontend** | Cloudscape UI with voice capture, audio playback, and live transcripts |
| **CDK Stack** | AgentCore Runtime, Cognito auth, CloudFront hosting, IAM roles, CloudWatch monitoring |

---

## Prerequisites

- **Python 3.12+** with [uv](https://docs.astral.sh/uv/getting-started/installation/) package manager
- **Node.js 16+** and npm
- **AWS CLI v2** configured with credentials
- **[Finch](https://github.com/runfinch/finch)** or Docker (for container builds)
- An **AWS account** with access to Amazon Bedrock (Nova Sonic model enabled)
- A microphone and speakers (or headphones)

---

## Quick Start

### 1. Clone and install

```bash
git clone https://github.com/aws-samples/REPO_NAME.git
cd REPO_NAME
uv sync
npm install
```

### 2. Configure AWS credentials

```bash
export AWS_ACCESS_KEY_ID=<your-key>
export AWS_SECRET_ACCESS_KEY=<your-secret>
export AWS_SESSION_TOKEN=<your-token>  # if using temporary credentials
export AWS_DEFAULT_REGION=us-east-1
```

Or use a named profile:

```bash
source ./setup_iam.sh --profile voice-assistant
```

### 3. Deploy to AWS

```bash
# Bootstrap CDK (first time only)
./deploy.sh bootstrap

# Deploy everything (frontend build, container push, CDK stack, auth config)
./deploy.sh deploy
```

### 4. Use the app

1. Open the **CloudFront URL** shown in `cdk-outputs.json` after deployment
2. Ask your administrator to create your user account (self-registration is disabled)
3. Sign in with the temporary password provided and set a new password
4. Click **"Start Conversation"**
5. Grant microphone permissions when prompted
6. Speak naturally — ask about EC2 instances, run SSM commands, or check backups

---

## Deployment Details

### Bootstrap CDK (first time only)

```bash
./deploy.sh bootstrap
```

### Create ECR repository and push container

```bash
# Create ECR repo (if not already created)
aws ecr create-repository --repository-name voice-assistant-backend

# Build and push ARM64 image, deploy CDK stack
./deploy.sh deploy
```

The `deploy.sh deploy` command handles frontend build, container push, CDK deployment, and frontend rebuild with auth config in one step.

After deployment, the app is available at the CloudFront URL shown in the outputs. Users are created by an administrator via the AWS Console or CLI, and WebSocket connections are automatically authenticated with SigV4 presigned URLs.

### Update the runtime after code changes

```bash
# Rebuild and push container
finch build --platform linux/arm64 -t voice-assistant-backend:latest .
finch tag voice-assistant-backend:latest ACCOUNT_ID.dkr.ecr.us-east-1.amazonaws.com/voice-assistant-backend:latest
finch push ACCOUNT_ID.dkr.ecr.us-east-1.amazonaws.com/voice-assistant-backend:latest

# Update AgentCore runtime
aws bedrock-agentcore-control update-agent-runtime \
  --agent-runtime-id YOUR_RUNTIME_ID \
  --agent-runtime-artifact '{"containerConfiguration":{"containerUri":"ACCOUNT_ID.dkr.ecr.us-east-1.amazonaws.com/voice-assistant-backend:latest"}}' \
  --network-configuration '{"networkMode":"PUBLIC"}' \
  --role-arn arn:aws:iam::ACCOUNT_ID:role/voice-assistant-dev-agentcore-role \
  --environment-variables '{"AWS_DEFAULT_REGION":"us-east-1","WS_PORT":"8080","VOICE_ID":"matthew"}'
```

---

## Project Structure

```
├── src/voice_based_aws_agent/       # Python backend
│   ├── main.py                      # CLI entry point
│   ├── config/config.py             # AgentConfig & model factory
│   └── utils/
│       ├── prompt_consent.py        # Dangerous operation consent protocol
│       └── voice_integration/
│           ├── server.py            # FastAPI server & BidiAgent lifecycle
│           └── bidi_channels.py     # WebSocket ↔ BidiAgent I/O bridges
├── src/                             # React frontend (App.js, VoiceAgent.js)
│   └── auth/                        # Cognito auth, credentials, SigV4 presigner
├── cdk/stacks/                      # CDK infrastructure
│   ├── voice_assistant_stack.py     # Main stack (AgentCore, IAM, logs, auth, frontend)
│   ├── auth_construct.py            # Cognito User Pool, Identity Pool, IAM role
│   ├── monitoring_construct.py      # CloudWatch dashboard & alarms
│   └── frontend_construct.py        # CloudFront + S3 static hosting
├── tests/                           # Unit & property-based tests
├── Dockerfile                       # Container image (uvicorn + FastAPI)
├── pyproject.toml                   # Python dependencies
└── deploy.sh                        # Deployment orchestration
```

---

## Supported AWS Operations

| Service | Operations |
|---------|------------|
| **Amazon EC2** | List/describe instances, start/stop/reboot, status monitoring, security groups, VPCs |
| **AWS Systems Manager (SSM)** | Run commands, patch management, document management, instance information |
| **AWS Backup** | List jobs/plans/vaults, start backup jobs, monitor status |

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `AWS_DEFAULT_REGION` | *(required)* | AWS region for API calls |
| `WS_PORT` | `8080` | WebSocket server port |
| `VOICE_ID` | `matthew` | Nova Sonic voice (`matthew`, `tiffany`, `amy`) |
| `LOG_LEVEL` | `INFO` | Python log level |
| `AGENTCORE_MEMORY_ID` | *(empty)* | AgentCore Memory ID for session persistence |

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| **WebSocket won't connect** | Ensure `REACT_APP_AGENTCORE_ENDPOINT` is set before the frontend build. Check browser console for presigning errors. |
| **AgentCore 1006/1011 errors** | Check container logs. The server must use FastAPI with `/ping` and `/ws` endpoints. Raw `websockets.serve()` doesn't work with AgentCore. |
| **"Unrecognized resource types" on CDK deploy** | Use `AWS::BedrockAgentCore::Runtime` (L1 CfnRuntime), not the alpha L2 construct which generates an invalid resource type. |
| **ECR "already exists" error** | If you created the ECR repo manually, use `ecr.Repository.from_repository_name()` in CDK instead of `ecr.Repository()`. |
| **Container architecture mismatch** | AgentCore requires ARM64. Build with `finch build --platform linux/arm64`. |

---

## Cleanup

```bash
# Destroy the CDK stack and all associated resources
./deploy.sh destroy

# Delete ECR repository (if no longer needed)
aws ecr delete-repository --repository-name voice-assistant-backend --force
```

---

## Security Considerations

This sample implements several good security practices out of the box, including Cognito
authentication with self-registration disabled, SigV4-presigned WebSocket URLs (1-hour
expiry) with auto-refreshing temporary credentials, tag-scoped IAM permissions for all
write operations, a voice-consent protocol for dangerous operations, audio input size
validation, and a CloudFront + S3 origin with HTTPS redirect, `BLOCK_ALL` public access,
and Origin Access Control.

Because it is a **sample**, the following hardening items are intentionally left as
exercises and **must be addressed before production use**:

| # | Area | Current behavior | Recommended production enhancement |
|---|------|------------------|------------------------------------|
| 1 | **Tool consent enforcement** | `BYPASS_TOOL_CONSENT="true"` — destructive operations rely on the LLM honoring the voice-consent protocol, with no server-side enforcement | Add server-side interception of tool calls for destructive operations |
| 2 | **WebSocket rate limiting** | No rate limiting; an authenticated user can exhaust resources or amplify cost | Enforce per-user connection limits and message throttling |
| 3 | **Session lifetime** | Sessions persist indefinitely | Enforce a maximum session duration (e.g., 1 hour) |
| 4 | **CloudFront WAF** | No WAF attached | Attach a WAF WebACL with AWS managed rule groups |
| 5 | **Security headers (CSP)** | No Content-Security-Policy headers | Add a CloudFront response headers policy with a strict CSP |
| 6 | **Retry behavior** | `MAX_RETRIES=50` without a circuit breaker; persistent failures tie up resources | Implement a circuit-breaker pattern |

### IAM scope

IAM permissions follow least privilege. All write operations — `ec2:Start/Stop/Reboot
Instances`, `ssm:SendCommand`, and `backup:StartBackupJob` — are restricted with
tag-based conditions (`Project` tag) so the agent can only act on resources it owns.
Read-only `Describe`/`List`/`Get` actions are intentionally broad because they are not
resource-scopeable in a meaningful way. Review and tighten these to match your
environment before deploying.

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for how to report a
security issue.

---

## Contributing

Contributions are welcome! Please see [CONTRIBUTING](CONTRIBUTING.md) for guidelines on how to submit bug reports, feature requests, and pull requests.

---

## License

This library is licensed under the MIT-0 License. See the [LICENSE](LICENSE) file.
