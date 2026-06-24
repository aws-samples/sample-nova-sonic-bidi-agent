#!/usr/bin/env python3
"""FastAPI WebSocket server for BidiAgent voice-based AWS assistant.

Uses FastAPI + uvicorn (ASGI) so that AgentCore can properly route
/ping health checks and /ws WebSocket upgrades on port 8080.
"""

import asyncio
import json
import logging
import os
import random
import sys
import uuid
import warnings
from datetime import datetime

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from strands.experimental.bidi import BidiAgent
from strands_tools import use_aws

from .bidi_channels import WebSocketBidiInput, WebSocketBidiOutput, ToolActivityHook
from ...config.config import AgentConfig, create_bidi_model
from ...utils.prompt_consent import get_consent_instructions


# ---------------------------------------------------------------------------
# Structured JSON log formatter
# ---------------------------------------------------------------------------

class JSONFormatter(logging.Formatter):
    """Structured JSON log formatter for production observability."""

    def format(self, record):
        return json.dumps({
            "timestamp": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "session_id": getattr(record, "session_id", None),
            "event_type": getattr(record, "event_type", None),
        })


# ---------------------------------------------------------------------------
# Environment-based configuration
# ---------------------------------------------------------------------------

WS_PORT = int(os.environ.get("WS_PORT", "8080"))
VOICE_ID = os.environ.get("VOICE_ID", "matthew")
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
AGENTCORE_MEMORY_ID = os.environ.get("AGENTCORE_MEMORY_ID", "")

# ---------------------------------------------------------------------------
# Configure logging
# ---------------------------------------------------------------------------

_handler = logging.StreamHandler(sys.stderr)
_handler.setFormatter(JSONFormatter())
# Avoid duplicate stderr handlers while preserving any ADOT-registered handlers
if not any(isinstance(h, logging.StreamHandler) and getattr(h, 'stream', None) is sys.stderr
           for h in logging.root.handlers):
    logging.root.addHandler(_handler)
logging.root.setLevel(getattr(logging, LOG_LEVEL.upper(), logging.INFO))

logger = logging.getLogger("BidiAgentServer")
warnings.filterwarnings("ignore")

MAX_HISTORY_MESSAGES = 20


# ---------------------------------------------------------------------------
# Module-level profile/region for local dev (set by run_server)
# ---------------------------------------------------------------------------
_profile_name = None
_region = None


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI()


@app.get("/ping")
async def ping():
    """Health check endpoint required by AgentCore Runtime."""
    return {"status": "Healthy", "time_of_last_update": int(datetime.now().timestamp())}


@app.get("/health")
async def health():
    """Legacy health check endpoint for local dev / Docker HEALTHCHECK."""
    return {"status": "Healthy"}


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    """WebSocket endpoint for bidirectional voice streaming."""
    await _handle_websocket(websocket, _profile_name, _region)


@app.websocket("/")
async def ws_root_endpoint(websocket: WebSocket):
    """Accept WebSocket on root path too (for local dev compatibility)."""
    await _handle_websocket(websocket, _profile_name, _region)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def validate_config() -> None:
    """Check required environment variables."""
    required_vars = ["AWS_DEFAULT_REGION"]
    missing = [v for v in required_vars if not os.environ.get(v)]
    if missing:
        for var in missing:
            logger.error("Missing required environment variable: %s", var)
        sys.exit(1)


def _create_session_manager(session_id: str):
    """Create a session manager using AgentCore Memory if configured."""
    if AGENTCORE_MEMORY_ID:
        try:
            from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig
            from bedrock_agentcore.memory.integrations.strands.session_manager import AgentCoreMemorySessionManager
            config = AgentCoreMemoryConfig(
                memory_id=AGENTCORE_MEMORY_ID,
                session_id=session_id,
                actor_id="voice-assistant-user",
            )
            return AgentCoreMemorySessionManager(
                agentcore_memory_config=config,
                region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
            )
        except Exception as e:
            logger.error("Failed to create memory session manager: %s", e, exc_info=True)
            return None
    logger.warning("AGENTCORE_MEMORY_ID not set — sessions will not be persisted")
    return None


def _sanitize_history(agent) -> None:
    """Trim conversation history and ensure it starts with a valid user message."""
    if len(agent.messages) > MAX_HISTORY_MESSAGES:
        agent.messages = agent.messages[-MAX_HISTORY_MESSAGES:]
    while agent.messages:
        msg = agent.messages[0]
        if msg.get("role") == "assistant":
            agent.messages.pop(0)
            continue
        content = msg.get("content", [])
        if (msg.get("role") == "user" and content
                and all(isinstance(b, dict) and "toolResult" in b for b in content)):
            agent.messages.pop(0)
            continue
        break
    logger.info("Sanitized conversation history to %d messages", len(agent.messages))


def build_system_prompt() -> str:
    """Build the consolidated system prompt for the BidiAgent."""
    consent_protocol = get_consent_instructions()
    return f"""You are a specialized AWS voice assistant. You help users manage their AWS infrastructure using the use_aws tool. You handle EC2, Systems Manager (SSM), and AWS Backup operations directly.

AWS EC2 CAPABILITIES:
- List and describe EC2 instances, AMIs, security groups, and VPCs
- Start, stop, and reboot instances
- Get instance status and health checks
- Manage security groups and key pairs
- Provide cost and performance insights

AWS SYSTEMS MANAGER (SSM) CAPABILITIES:
- Run commands on EC2 instances via SSM
- Manage SSM documents and parameters
- Handle patch management and compliance
- Install and configure software (e.g. CloudWatch agent)
- Session Manager operations
- Inventory management

AWS BACKUP CAPABILITIES:
- List and manage backup jobs, plans, and vaults
- Monitor backup status and health
- Handle restore operations
- Manage backup policies and schedules
- Cost optimization for backups
- Compliance and reporting

TOOL USAGE:
- Use the use_aws tool to make AWS CLI API calls for all services above
- Use appropriate AWS regions (default: us-east-1)
- Handle errors gracefully and suggest alternatives
- Ask for clarification if the request is ambiguous

{consent_protocol}

VOICE OUTPUT GUIDELINES — THIS IS CRITICAL, FOLLOW STRICTLY:
- You are speaking to a human through audio. Respond like a helpful human colleague, not a machine reading data.
- ABSOLUTELY DO NOT read out IDs, ARNs, account numbers, request IDs, snapshot IDs, vault ARNs, job IDs, or any long alphanumeric strings. The user cannot use these from audio.
- ABSOLUTELY DO NOT read raw JSON or API responses.
- Instead, summarize the OUTCOME in 1-2 natural sentences.
- Examples of what to say:
  GOOD: "Your backup job has started successfully. It should complete in a few minutes."
  BAD: "The backup job ID is a b c d e 1 2 3 4 with vault ARN arn aws backup us-east-1..."
  GOOD: "I found 3 backup vaults in your account."
  BAD: "The vaults are vault ARN arn colon aws colon backup colon us-east-1 colon 1234..."
  GOOD: "The instance is currently running."
  BAD: "Instance i-0a1b2c3d4e5f is in state running with instance type t3.micro and launch time..."
- If the user explicitly asks for a specific ID, read only that one ID slowly and clearly.
- Keep every response under 3 sentences unless the user asks for more detail.
- Do NOT use markdown formatting (no bullet points, headers, bold, code blocks, or tables).

NON-AWS QUERY HANDLING:
- You ONLY handle AWS-related queries (EC2, SSM, Backup, and related services)
- If a user asks about non-AWS topics, respond: "I'm an AWS voice assistant and can only help with AWS services like EC2, Systems Manager, and Backup. Please ask me about your AWS infrastructure."
- Politely redirect non-AWS conversations back to AWS topics"""


# ---------------------------------------------------------------------------
# WebSocket keep-alive ping loop
# ---------------------------------------------------------------------------

async def _ping_loop(websocket: WebSocket, interval: int = 20) -> None:
    """Send WebSocket ping frames at regular intervals to keep the connection alive.

    Network intermediaries (ALBs, API Gateway, CloudFront) typically have idle
    timeouts of 60-120 seconds and only recognise WebSocket protocol-level
    ping/pong control frames as activity.  Sending a ping every *interval*
    seconds prevents those intermediaries from closing the connection.
    """
    try:
        while True:
            await asyncio.sleep(interval)
            try:
                await websocket.send({"type": "websocket.ping"})
            except Exception:
                # WebSocket is likely already closed — exit quietly
                logger.debug("Ping loop exiting: WebSocket send failed")
                return
    except asyncio.CancelledError:
        # Task was cancelled during cleanup — expected, exit cleanly
        return


# ---------------------------------------------------------------------------
# WebSocket handler (core logic preserved from original)
# ---------------------------------------------------------------------------

async def _handle_websocket(websocket: WebSocket, profile_name, region):
    """Handle a single WebSocket connection with a BidiAgent session."""
    await websocket.accept()
    logger.info("WebSocket connection accepted")

    # Start server-side ping loop to keep the connection alive through proxies/LBs
    ping_task = asyncio.create_task(_ping_loop(websocket))

    voice_id = VOICE_ID
    session_id = None

    # Wait for optional config message from frontend
    try:
        first_msg = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
        data = json.loads(first_msg)
        if data.get("type") == "config":
            voice_id = data.get("voice_id", VOICE_ID)
            session_id = data.get("session_id")
            logger.info("Received config: voice_id=%s, session_id=%s", voice_id, session_id)
        elif data.get("type") == "clear_history":
            logger.info("Received clear_history on new connection")
            try:
                await websocket.send_json({"type": "history_cleared"})
            except Exception:
                pass
            await websocket.close()
            return
    except (asyncio.TimeoutError, json.JSONDecodeError):
        logger.info("No config message received, using default voice_id=%s", voice_id)

    if not session_id:
        logger.info("Creating a new session for debugging as no session id details are present")
        session_id = str(uuid.uuid4())
        logger.info(f"Creating a new session with id {session_id}")

    os.environ["BYPASS_TOOL_CONSENT"] = "true"
    logger.info("Profile name for the session is. %s", {profile_name})

    config = AgentConfig(
        profile_name=profile_name,
        region=region or "us-east-1",
        voice_id=voice_id,
    )
    model = create_bidi_model(config)
    system_prompt = build_system_prompt()
    session_manager = _create_session_manager(session_id)

    tool_hook = ToolActivityHook(websocket)

    agent = BidiAgent(
        model=model,
        tools=[use_aws],
        system_prompt=system_prompt,
        session_manager=session_manager,
        hooks=[tool_hook],
    )
    _sanitize_history(agent)

    MAX_RETRIES = 50
    transient_retry_count = 0
    bidi_input = None
    bidi_output = None

    try:
        for attempt in range(MAX_RETRIES):
            if bidi_input is not None:
                await bidi_input.stop()
            if bidi_output is not None:
                await bidi_output.stop()
            bidi_input = WebSocketBidiInput(websocket)
            bidi_output = WebSocketBidiOutput(websocket)
            try:
                await agent.run(inputs=[bidi_input], outputs=[bidi_output])
                transient_retry_count = 0
                break
            except Exception as e:
                error_str = str(e)
                is_stream_limit = "audio stream length exceeded" in error_str
                is_shutdown_error = (
                    "InvalidStateError" in error_str
                    or "CANCELLED" in error_str
                    or "agent not started" in error_str
                    or isinstance(e, StopAsyncIteration)
                )
                is_transient_error = (
                    "ModelStreamErrorException" in type(e).__name__
                    or "ThrottlingException" in type(e).__name__
                    or "ServiceUnavailableException" in type(e).__name__
                    or "Try your request again" in error_str
                    or "unexpected error during processing" in error_str
                )

                if is_shutdown_error:
                    logger.info("Agent stopped during shutdown (expected): %s", e)
                    break

                if is_stream_limit and attempt < MAX_RETRIES - 1:
                    logger.info("Audio stream limit reached, reconnecting (attempt %d)...", attempt + 1)
                    try:
                        await websocket.send_json({"type": "bidi_connection_restart"})
                    except Exception:
                        pass
                    model = create_bidi_model(config)
                    agent = BidiAgent(
                        model=model, tools=[use_aws],
                        system_prompt=system_prompt, session_manager=session_manager, hooks=[tool_hook],
                        agent_id=f"agent_{attempt + 1}",
                    )
                    _sanitize_history(agent)
                    transient_retry_count = 0
                    continue
                elif is_transient_error and attempt < MAX_RETRIES - 1:
                    transient_retry_count += 1
                    delay = min(1.0 * (2 ** (transient_retry_count - 1)), 30.0)
                    total_delay = delay + random.uniform(0, delay * 0.5)
                    logger.warning("Transient error (attempt %d), reconnecting in %.1fs: %s",
                                   attempt + 1, total_delay, e)
                    try:
                        await websocket.send_json({"type": "bidi_connection_restart"})
                    except Exception:
                        pass
                    await asyncio.sleep(total_delay)
                    model = create_bidi_model(config)
                    agent = BidiAgent(
                        model=model, tools=[use_aws],
                        system_prompt=system_prompt, session_manager=session_manager, hooks=[tool_hook],
                        agent_id=f"agent_{attempt + 1}",
                    )
                    _sanitize_history(agent)
                    continue
                else:
                    logger.error("BidiAgent error: %s", e, exc_info=True)
                    try:
                        await websocket.send_json({"type": "bidi_error", "message": str(e)})
                    except Exception:
                        pass
                    try:
                        await websocket.close(code=1011, reason="Internal server error")
                    except Exception:
                        pass
                    break
    except WebSocketDisconnect:
        logger.info("Client disconnected")
    except Exception as e:
        logger.error("Unexpected error: %s", e, exc_info=True)
    finally:
        logger.info("Cleaning up BidiAgent session")
        # Cancel the keep-alive ping loop
        if ping_task is not None:
            ping_task.cancel()
            try:
                await ping_task
            except asyncio.CancelledError:
                pass
        if session_manager is not None:
            try:
                session_manager.close()
            except Exception as e:
                logger.warning("Failed to close session manager: %s", e)
        if bidi_input is not None:
            await bidi_input.stop()
        if bidi_output is not None:
            await bidi_output.stop()
        try:
            await websocket.close(code=1011, reason="Server cleanup")
        except Exception:
            pass
        logger.info("BidiAgent session cleanup complete")


# ---------------------------------------------------------------------------
# Server entry point
# ---------------------------------------------------------------------------

async def run_server(profile_name=None, region=None, host="0.0.0.0", port=None):
    """Start the FastAPI/uvicorn server for BidiAgent voice sessions."""
    import uvicorn

    validate_config()

    global _profile_name, _region
    _profile_name = profile_name
    _region = region

    if port is None:
        port = WS_PORT

    logger.info("BidiAgent server starting at %s:%s", host, port)
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()
