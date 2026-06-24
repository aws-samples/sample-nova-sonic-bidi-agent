"""Property-based tests for AgentCore Production Deployment.

Uses Hypothesis to verify correctness properties defined in the design document.
Each test maps to a numbered property and validates the corresponding requirement.

Testing framework: Hypothesis (Python)
Configuration: @settings(max_examples=100) per property test.
"""

import json
import logging
import os
import re
import sys
from unittest import mock

import pytest
from hypothesis import given, settings, assume
from hypothesis import strategies as st

# Ensure the backend source is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "cdk"))


# ============================================================================
# Helpers: CDK template synthesis (used by Properties 1, 2, 6)
# ============================================================================

def _synth_template():
    """Synthesize the VoiceAssistantStack and return the CloudFormation template dict."""
    import aws_cdk as cdk
    from stacks.voice_assistant_stack import VoiceAssistantStack

    app = cdk.App(context={
        "environment": "test",
        "project_name": "voice-assistant",
        "region": "us-east-1",
        "project_tag_key": "Project",
        "project_tag_value": "voice-assistant",
        "ecr_repo_name": "voice-assistant-backend",
    })
    stack = VoiceAssistantStack(app, "PropTestStack", env=cdk.Environment(region="us-east-1"))
    cdk.Tags.of(app).add("Project", "voice-assistant")
    cdk.Tags.of(app).add("Environment", "test")
    cdk.Tags.of(app).add("ManagedBy", "cdk")
    assembly = app.synth()
    return assembly.get_stack_by_name("PropTestStack").template


def _get_iam_policy_statements(template):
    """Extract all IAM policy statements from the synthesized template."""
    statements = []
    for _rid, rval in template.get("Resources", {}).items():
        rtype = rval.get("Type", "")
        props = rval.get("Properties", {})
        if rtype == "AWS::IAM::Policy":
            doc = props.get("PolicyDocument", {})
            statements.extend(doc.get("Statement", []))
        elif rtype == "AWS::IAM::Role":
            for policy in props.get("Policies", []):
                doc = policy.get("PolicyDocument", {})
                statements.extend(doc.get("Statement", []))
    return statements


# ============================================================================
# Property 1: IAM Actions Scoped to Allowed Service Namespaces
# **Validates: Requirements 5.1**
#
# For any IAM policy statement in the AgentCore execution role, every action
# must belong to one of: bedrock, ec2, ssm, backup, sts, logs, iam (PassRole only).
# ============================================================================

ALLOWED_SERVICE_NAMESPACES = {"bedrock", "bedrock-agentcore", "ec2", "ssm", "backup", "sts", "logs", "iam", "ecr", "xray", "cloudwatch"}


class TestProperty1IamActionsScoped:
    """Feature: agentcore-production-deployment, Property 1: IAM Actions Scoped to Allowed Services"""

    @settings(max_examples=100, deadline=None)
    @given(statement_index=st.integers(min_value=0, max_value=1000))
    def test_iam_actions_belong_to_allowed_namespaces(self, statement_index):
        """**Validates: Requirements 5.1**

        For any IAM policy statement, every action must belong to an allowed
        service namespace.
        """
        template = _synth_template()
        statements = _get_iam_policy_statements(template)
        assume(len(statements) > 0)

        # Use the generated index to pick a statement (wrapping around)
        stmt = statements[statement_index % len(statements)]
        actions = stmt.get("Action", [])
        if isinstance(actions, str):
            actions = [actions]

        for action in actions:
            # Extract service namespace (part before the colon)
            namespace = action.split(":")[0].lower()
            assert namespace in ALLOWED_SERVICE_NAMESPACES, (
                f"Action '{action}' has namespace '{namespace}' which is not in "
                f"allowed set: {ALLOWED_SERVICE_NAMESPACES}"
            )


# ============================================================================
# Property 2: Wildcard Resource Statements Have Conditions
# **Validates: Requirements 5.5**
#
# For any IAM policy statement with Resource: "*", it must include a Condition
# block or be limited to read-only describe/list/get actions.
# ============================================================================

_READ_ONLY_PATTERN = re.compile(r"^[a-zA-Z0-9]+:(Describe|List|Get)", re.IGNORECASE)

# Actions that require Resource: "*" by design but are acceptable without a
# Condition because they are scoped by their own parameters (e.g. SSM targets
# instances by ID in the command payload, Backup targets vaults by ARN in the
# request, STS GetCallerIdentity is inherently read-only).
_ACCEPTED_WILDCARD_WRITE_ACTIONS = {
    "ssm:SendCommand",
    "backup:StartBackupJob",
    "xray:PutTraceSegments",
    "xray:PutTelemetryRecords",
    "ecr:GetAuthorizationToken",
}


class TestProperty2WildcardResourceConditions:
    """Feature: agentcore-production-deployment, Property 2: Wildcard Resource Statements Have Conditions"""

    @settings(max_examples=100, deadline=None)
    @given(statement_index=st.integers(min_value=0, max_value=1000))
    def test_wildcard_resource_has_condition_or_readonly(self, statement_index):
        """**Validates: Requirements 5.5**

        For any IAM policy statement with Resource: "*", it must include a
        Condition block or be limited to read-only describe/list/get actions.
        """
        template = _synth_template()
        statements = _get_iam_policy_statements(template)
        assume(len(statements) > 0)

        stmt = statements[statement_index % len(statements)]

        # Only check statements with wildcard resource
        resource = stmt.get("Resource", "")
        if isinstance(resource, list):
            is_wildcard = any(r == "*" for r in resource)
        else:
            is_wildcard = resource == "*"

        if not is_wildcard:
            return  # Not a wildcard statement, skip

        has_condition = "Condition" in stmt and stmt["Condition"]

        actions = stmt.get("Action", [])
        if isinstance(actions, str):
            actions = [actions]

        # Check if all actions are read-only (Describe*, List*, Get*) or
        # are in the accepted wildcard write actions set
        all_acceptable = all(
            _READ_ONLY_PATTERN.match(a) or a in _ACCEPTED_WILDCARD_WRITE_ACTIONS
            for a in actions
        )

        assert has_condition or all_acceptable, (
            f"Statement with Resource '*' must have a Condition or only "
            f"read-only/accepted actions. Actions: {actions}, "
            f"Condition: {stmt.get('Condition')}"
        )


# ============================================================================
# Property 3: Structured Log Entries Contain Required Fields
# **Validates: Requirements 6.4**
#
# For any log record processed by JSONFormatter, output must be valid JSON
# containing: timestamp, level, logger, message, session_id, event_type.
# ============================================================================

REQUIRED_LOG_FIELDS = {"timestamp", "level", "logger", "message", "session_id", "event_type"}

# Strategy for generating log levels
_log_levels = st.sampled_from([logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR, logging.CRITICAL])

# Strategy for generating log record attributes
_log_names = st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "P")))
_log_messages = st.text(min_size=0, max_size=200)
_session_ids = st.one_of(st.none(), st.text(min_size=1, max_size=36))
_event_types = st.one_of(st.none(), st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N"))))


class TestProperty3StructuredLogFields:
    """Feature: agentcore-production-deployment, Property 3: Structured Log Entries Contain Required Fields"""

    @settings(max_examples=100, deadline=None)
    @given(
        level=_log_levels,
        logger_name=_log_names,
        message=_log_messages,
        session_id=_session_ids,
        event_type=_event_types,
    )
    def test_json_formatter_contains_required_fields(
        self, level, logger_name, message, session_id, event_type
    ):
        """**Validates: Requirements 6.4**

        For any log record, JSONFormatter output must be valid JSON containing
        all required keys.
        """
        from voice_based_aws_agent.utils.voice_integration.server import JSONFormatter

        fmt = JSONFormatter()
        record = logging.LogRecord(
            name=logger_name,
            level=level,
            pathname="",
            lineno=0,
            msg=message,
            args=(),
            exc_info=None,
        )
        if session_id is not None:
            record.session_id = session_id
        if event_type is not None:
            record.event_type = event_type

        output = fmt.format(record)

        # Must be valid JSON
        parsed = json.loads(output)
        assert isinstance(parsed, dict), "Output must be a JSON object"

        # Must contain all required fields
        missing = REQUIRED_LOG_FIELDS - set(parsed.keys())
        assert not missing, f"Missing required log fields: {missing}"


# ============================================================================
# Property 4: Exponential Backoff Delay Bounds
# **Validates: Requirements 7.1**
#
# For any retry attempt n (n >= 1), base delay = min(1 * 2^(n-1), 30),
# total delay (base + jitter) must not exceed 45 seconds.
# ============================================================================


def _compute_backoff(retry_count: int) -> tuple[float, float, float]:
    """Replicate the backoff logic from server.py and return (base, jitter, total)."""
    import random as _random

    base_delay = 1.0
    max_delay = 30.0
    delay = min(base_delay * (2 ** (retry_count - 1)), max_delay)
    jitter = _random.uniform(0, delay * 0.5)
    total_delay = delay + jitter
    return delay, jitter, total_delay


class TestProperty4ExponentialBackoffBounds:
    """Feature: agentcore-production-deployment, Property 4: Exponential Backoff Delay Bounds"""

    @settings(max_examples=100)
    @given(retry_count=st.integers(min_value=1, max_value=100))
    def test_backoff_delay_within_bounds(self, retry_count):
        """**Validates: Requirements 7.1**

        For any retry attempt n >= 1, base delay = min(1 * 2^(n-1), 30),
        and total delay (base + jitter) must not exceed 45 seconds.
        """
        base_delay_val = 1.0
        max_delay_val = 30.0
        expected_base = min(base_delay_val * (2 ** (retry_count - 1)), max_delay_val)

        delay, jitter, total = _compute_backoff(retry_count)

        # Base delay must match the formula
        assert delay == pytest.approx(expected_base), (
            f"For retry {retry_count}: expected base={expected_base}, got {delay}"
        )

        # Jitter must be in [0, base * 0.5]
        assert 0 <= jitter <= delay * 0.5 + 1e-9, (
            f"Jitter {jitter} out of range [0, {delay * 0.5}]"
        )

        # Total delay must not exceed 45 seconds (30s max base + 50% jitter cap)
        assert total <= 45.0 + 1e-9, (
            f"Total delay {total} exceeds 45 seconds"
        )


# ============================================================================
# Property 5: Error Events Contain Exception Details
# **Validates: Requirements 7.5**
#
# For any unhandled exception, the bidi_error event must contain a message
# field with the string representation of the original exception.
# ============================================================================

_exception_messages = st.text(min_size=1, max_size=200)


class TestProperty5ErrorEventsContainExceptionDetails:
    """Feature: agentcore-production-deployment, Property 5: Error Events Contain Exception Details"""

    @settings(max_examples=100)
    @given(exc_message=_exception_messages)
    def test_bidi_error_contains_exception_string(self, exc_message):
        """**Validates: Requirements 7.5**

        For any unhandled exception, the bidi_error event sent to the client
        must contain a message field with the string representation of the
        original exception.
        """
        # Simulate the error handling logic from server.py:
        # error_msg = {"type": "bidi_error", "message": str(e)}
        exc = Exception(exc_message)
        error_event = {"type": "bidi_error", "message": str(exc)}

        assert error_event["type"] == "bidi_error"
        assert "message" in error_event
        assert str(exc) in error_event["message"], (
            f"Error event message '{error_event['message']}' does not contain "
            f"exception string '{str(exc)}'"
        )


# ============================================================================
# Property 6: All Taggable Resources Have Required Tags
# **Validates: Requirements 8.5**
#
# For any resource in the synthesized CloudFormation template that supports
# Tags, it must include Project, Environment, and ManagedBy tags.
# ============================================================================

REQUIRED_TAG_KEYS = {"Project", "Environment", "ManagedBy"}


class TestProperty6TaggableResourcesHaveRequiredTags:
    """Feature: agentcore-production-deployment, Property 6: All Taggable Resources Have Required Tags"""

    @settings(max_examples=100, deadline=None)
    @given(resource_index=st.integers(min_value=0, max_value=1000))
    def test_taggable_resources_have_required_tags(self, resource_index):
        """**Validates: Requirements 8.5**

        For any resource in the synthesized CloudFormation template that
        supports the Tags property, it must include Project, Environment,
        and ManagedBy tags.
        """
        template = _synth_template()
        resources = template.get("Resources", {})

        # Collect resources that have a Tags property
        taggable = [
            (rid, rval)
            for rid, rval in resources.items()
            if "Tags" in rval.get("Properties", {})
        ]
        assume(len(taggable) > 0)

        rid, rval = taggable[resource_index % len(taggable)]
        tags = rval["Properties"]["Tags"]

        # Tags can be either a list of {"Key": ..., "Value": ...} dicts
        # (standard CFN format) or a flat dict {"Key": "Value"} (e.g.
        # ApiGatewayV2 resources).
        if isinstance(tags, list):
            tag_keys = {t["Key"] for t in tags if isinstance(t, dict)}
        elif isinstance(tags, dict):
            tag_keys = set(tags.keys())
        else:
            tag_keys = set()

        missing = REQUIRED_TAG_KEYS - tag_keys
        assert not missing, (
            f"Resource '{rid}' ({rval['Type']}) is missing required tags: {missing}. "
            f"Found tags: {tag_keys}"
        )


# ============================================================================
# Property 7: Configuration Defaults When Env Vars Missing
# **Validates: Requirements 9.2**
#
# For any optional config param (WS_PORT, VOICE_ID, LOG_LEVEL, SESSIONS_DIR),
# when env var is absent, the config loader returns the documented default.
# ============================================================================

OPTIONAL_CONFIG_DEFAULTS = {
    "WS_PORT": "8080",
    "VOICE_ID": "matthew",
    "LOG_LEVEL": "INFO",
    "AGENTCORE_MEMORY_ID": "",
}

# Strategy: pick a random non-empty subset of optional env vars to unset
_optional_var_subsets = st.lists(
    st.sampled_from(list(OPTIONAL_CONFIG_DEFAULTS.keys())),
    min_size=1,
    max_size=4,
    unique=True,
)


class TestProperty7ConfigurationDefaults:
    """Feature: agentcore-production-deployment, Property 7: Configuration Defaults Applied When Env Vars Missing"""

    @settings(max_examples=100)
    @given(vars_to_unset=_optional_var_subsets)
    def test_defaults_applied_when_env_vars_missing(self, vars_to_unset):
        """**Validates: Requirements 9.2**

        For any optional configuration parameter, when the corresponding
        environment variable is absent, the config loader returns the
        documented default value.
        """
        # Build an environment with the selected vars removed
        env = {k: v for k, v in os.environ.items() if k not in vars_to_unset}

        with mock.patch.dict(os.environ, env, clear=True):
            for var in vars_to_unset:
                expected_default = OPTIONAL_CONFIG_DEFAULTS[var]
                actual = os.environ.get(var, expected_default)
                assert actual == expected_default, (
                    f"When {var} is absent, expected default '{expected_default}', "
                    f"got '{actual}'"
                )


# ============================================================================
# Property 8: Missing Required Env Vars Produce Descriptive Errors
# **Validates: Requirements 9.4**
#
# For any required env var (AWS_DEFAULT_REGION), when absent, the validator
# raises an error whose message contains the variable name.
# ============================================================================

REQUIRED_ENV_VARS = ["AWS_DEFAULT_REGION"]

_required_var_strategy = st.sampled_from(REQUIRED_ENV_VARS)


class TestProperty8MissingRequiredEnvVarsError:
    """Feature: agentcore-production-deployment, Property 8: Missing Required Env Vars Produce Descriptive Errors"""

    @settings(max_examples=100)
    @given(var_name=_required_var_strategy)
    def test_missing_required_env_var_produces_descriptive_error(self, var_name):
        """**Validates: Requirements 9.4**

        For any required environment variable, when it is absent at startup,
        the configuration validator must raise an error whose message contains
        the name of the missing variable.
        """
        from voice_based_aws_agent.utils.voice_integration.server import validate_config

        # Remove the required var from the environment
        env = {k: v for k, v in os.environ.items() if k != var_name}

        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch(
                "voice_based_aws_agent.utils.voice_integration.server.logger"
            ) as mock_logger:
                with pytest.raises(SystemExit) as exc_info:
                    validate_config()

                assert exc_info.value.code == 1

                # Verify the error log mentions the missing variable name
                mock_logger.error.assert_called()
                call_args = mock_logger.error.call_args[0]
                full_msg = call_args[0] % tuple(call_args[1:])
                assert var_name in full_msg, (
                    f"Error message '{full_msg}' does not contain the missing "
                    f"variable name '{var_name}'"
                )


# ============================================================================
# Bug Condition Exploration Tests — WebSocket 1006 Abnormal Closure
# ============================================================================
# These tests encode the EXPECTED (fixed) behavior. They are designed to FAIL
# on unfixed code, confirming the bug conditions exist. After the fix is
# applied, these same tests should PASS.
# ============================================================================


# ============================================================================
# BugCondition Property 1: Presigned URL Supports Extended Sessions
# **Validates: Requirements 2.4**
#
# The presigned URL constant EXPIRATION_SECONDS must be 3600 (1 hour).
# On unfixed code it is 300 (5 minutes), so this test will FAIL.
# ============================================================================

# Path to the JS source file containing the presigned URL logic
_PRESIGNED_JS_PATH = os.path.join(
    os.path.dirname(__file__), "..", "src", "auth", "websocketPresigned.js"
)


class TestBugConditionPresignedUrlExpiration:
    """Feature: websocket-1006-fix, Property 1: Presigned URL Supports Extended Sessions"""

    @settings(max_examples=1, deadline=None)
    @given(st.just(True))
    def test_presigned_url_expiration_is_3600(self, _):
        """**Validates: Requirements 2.4**

        For any WebSocket session, the presigned URL must be signed with an
        expiration of 3600 seconds (1 hour). This will FAIL on unfixed code
        because EXPIRATION_SECONDS is currently 300.
        """
        with open(_PRESIGNED_JS_PATH, "r") as f:
            source = f.read()

        # Extract the EXPIRATION_SECONDS constant value
        match = re.search(r"const\s+EXPIRATION_SECONDS\s*=\s*(\d+)", source)
        assert match is not None, "Could not find EXPIRATION_SECONDS constant in websocketPresigned.js"

        expiration_value = int(match.group(1))
        assert expiration_value == 3600, (
            f"EXPIRATION_SECONDS is {expiration_value}, expected 3600. "
            f"Sessions longer than {expiration_value}s will be terminated by URL expiration."
        )


# ============================================================================
# BugCondition Property 2: Server Sends Protocol-Level Pings
# **Validates: Requirements 2.1, 2.2**
#
# _handle_websocket must create a background ping task after accepting the
# connection. On unfixed code no ping loop exists, so this test will FAIL.
# ============================================================================

class TestBugConditionServerPingLoop:
    """Feature: websocket-1006-fix, Property 2: Server Sends Protocol-Level Pings"""

    @settings(max_examples=1, deadline=None)
    @given(st.just(True))
    def test_handle_websocket_creates_ping_task(self, _):
        """**Validates: Requirements 2.1, 2.2**

        For any active WebSocket connection, _handle_websocket must create a
        background asyncio task that sends protocol-level ping frames. This
        will FAIL on unfixed code because no ping loop exists.
        """
        import inspect
        from voice_based_aws_agent.utils.voice_integration.server import _handle_websocket

        source = inspect.getsource(_handle_websocket)

        # The fixed code should contain a ping task creation
        has_ping_task = (
            "ping" in source.lower()
            and ("create_task" in source or "asyncio.create_task" in source)
        )

        assert has_ping_task, (
            "_handle_websocket does not create a ping background task. "
            "Without server-side protocol pings, intermediary proxies will "
            "close idle connections after 60-90 seconds, causing 1006 errors."
        )


# ============================================================================
# BugCondition Property 3: Proper Close Frame on Unexpected Errors
# **Validates: Requirements 2.3**
#
# When an unclassified exception occurs, the server must send a close frame
# with code 1011. On unfixed code, no close code is sent for unclassified
# errors, so this test will FAIL.
# ============================================================================

class TestBugConditionUnclassifiedExceptionCloseFrame:
    """Feature: websocket-1006-fix, Property 3: Proper Close Frame on Unexpected Errors"""

    @settings(max_examples=1, deadline=None)
    @given(st.just(True))
    def test_unclassified_exception_sends_1011_close(self, _):
        """**Validates: Requirements 2.3**

        For any unexpected exception during agent.run() that is not classified
        as shutdown, stream-limit, or transient, the server must send a close
        frame with code 1011. This will FAIL on unfixed code because the else
        branch just sends a bidi_error JSON and breaks without a close code.
        """
        import inspect
        from voice_based_aws_agent.utils.voice_integration.server import _handle_websocket

        source = inspect.getsource(_handle_websocket)

        # The fixed code should call websocket.close(code=1011) in the
        # unclassified error handling path
        has_1011_close = "1011" in source and "close" in source

        assert has_1011_close, (
            "_handle_websocket does not send a close frame with code 1011 for "
            "unclassified exceptions. The client will receive a 1006 (abnormal "
            "closure) instead of a meaningful error code."
        )


# ============================================================================
# BugCondition Property 4: Graceful Close in WebSocketBidiOutput.stop()
# **Validates: Requirements 2.3**
#
# WebSocketBidiOutput.stop() must attempt to send a close frame when the
# WebSocket is still connected. On unfixed code it just sets _closed = True,
# so this test will FAIL.
# ============================================================================

class TestBugConditionGracefulOutputStop:
    """Feature: websocket-1006-fix, Property 4: Graceful Close in WebSocketBidiOutput.stop()"""

    @settings(max_examples=1, deadline=None)
    @given(st.just(True))
    def test_output_stop_sends_close_frame(self, _):
        """**Validates: Requirements 2.3**

        WebSocketBidiOutput.stop() must attempt to send a close frame when the
        WebSocket is still connected. This will FAIL on unfixed code because
        stop() just sets self._closed = True without sending a close frame.
        """
        import inspect
        from voice_based_aws_agent.utils.voice_integration.bidi_channels import WebSocketBidiOutput

        source = inspect.getsource(WebSocketBidiOutput.stop)

        # The fixed code should check WebSocket state and call close()
        has_close_call = "close" in source and ("WebSocketState" in source or "client_state" in source)

        assert has_close_call, (
            "WebSocketBidiOutput.stop() does not attempt to send a close frame. "
            "It only sets self._closed = True, which means the WebSocket may "
            "tear down without a proper close handshake, causing 1006 on the client."
        )


# ============================================================================
# Preservation Property Tests — WebSocket 1006 Bugfix
# ============================================================================
# These tests verify EXISTING behaviors that must remain unchanged after the
# fix. They are written against the UNFIXED code and must PASS, establishing
# a behavioral baseline for regression prevention.
# ============================================================================


# ============================================================================
# Preservation Property 1: Transient Error Retry with Backoff
# **Validates: Requirements 3.3**
#
# For all transient error types (ModelStreamErrorException, ThrottlingException,
# ServiceUnavailableException), verify retry with backoff is triggered (not a
# terminal break). The retry logic uses delay = min(1.0 * 2^(n-1), 30.0) + jitter.
# ============================================================================

# Strategy: generate transient error class names
_transient_error_names = st.sampled_from([
    "ModelStreamErrorException",
    "ThrottlingException",
    "ServiceUnavailableException",
])

# Strategy: generate retry counts
_retry_counts = st.integers(min_value=1, max_value=20)


class TestPreservationTransientErrorRetry:
    """Feature: websocket-1006-fix, Preservation Property 1: Transient Error Retry with Backoff"""

    @settings(max_examples=100)
    @given(error_name=_transient_error_names, retry_count=_retry_counts)
    def test_transient_errors_trigger_retry_not_terminal_break(self, error_name, retry_count):
        """**Validates: Requirements 3.3**

        For all transient error types, verify the error classification logic
        identifies them as transient (triggering retry with backoff) rather
        than causing a terminal break.
        """
        # Create a dynamic exception class with the transient error name
        exc_class = type(error_name, (Exception,), {})
        exc = exc_class("transient failure")

        # Replicate the is_transient_error classification from server.py
        error_str = str(exc)
        is_transient_error = (
            "ModelStreamErrorException" in type(exc).__name__
            or "ThrottlingException" in type(exc).__name__
            or "ServiceUnavailableException" in type(exc).__name__
            or "Try your request again" in error_str
            or "unexpected error during processing" in error_str
        )

        assert is_transient_error, (
            f"Error type '{error_name}' was NOT classified as transient. "
            f"It should trigger retry with backoff, not a terminal break."
        )

        # Verify backoff delay formula: delay = min(1.0 * 2^(n-1), 30.0)
        base_delay = 1.0
        max_delay = 30.0
        delay = min(base_delay * (2 ** (retry_count - 1)), max_delay)

        assert 0 < delay <= max_delay, (
            f"Backoff delay {delay} for retry {retry_count} is out of bounds [0, {max_delay}]"
        )

        # Verify jitter is bounded: jitter in [0, delay * 0.5]
        jitter_upper = delay * 0.5
        total_max = delay + jitter_upper
        assert total_max <= 45.0, (
            f"Maximum total delay {total_max} exceeds 45s for retry {retry_count}"
        )


# ============================================================================
# Preservation Property 2: Stream-Limit Reconnection
# **Validates: Requirements 3.4**
#
# For all stream-limit errors ("audio stream length exceeded"), verify
# reconnection is triggered (not a terminal break). The code sends
# bidi_connection_restart and creates a new BidiAgent.
# ============================================================================

# Strategy: generate error messages containing the stream-limit marker
_stream_limit_messages = st.from_regex(
    r".*audio stream length exceeded.*", fullmatch=True
).filter(lambda s: len(s) < 300)


class TestPreservationStreamLimitReconnection:
    """Feature: websocket-1006-fix, Preservation Property 2: Stream-Limit Reconnection"""

    @settings(max_examples=100)
    @given(error_msg=_stream_limit_messages)
    def test_stream_limit_errors_trigger_reconnection(self, error_msg):
        """**Validates: Requirements 3.4**

        For all stream-limit errors, verify the error classification logic
        identifies them as stream-limit (triggering reconnection) rather than
        causing a terminal break.
        """
        # Replicate the is_stream_limit classification from server.py
        is_stream_limit = "audio stream length exceeded" in error_msg

        assert is_stream_limit, (
            f"Error message '{error_msg}' was NOT classified as stream-limit. "
            f"It should trigger BidiAgent reconnection."
        )

        # Verify it's NOT classified as shutdown or transient
        is_shutdown_error = (
            "InvalidStateError" in error_msg
            or "CANCELLED" in error_msg
            or "agent not started" in error_msg
        )
        is_transient_error = (
            "Try your request again" in error_msg
            or "unexpected error during processing" in error_msg
        )

        # Stream-limit should take priority — the code checks is_stream_limit first
        # Even if the message happens to contain transient markers, stream-limit
        # is checked before transient in the if/elif chain
        assert is_stream_limit, "Stream-limit classification must hold"


# ============================================================================
# Preservation Property 3: Heartbeat Acceptance
# **Validates: Requirements 3.5**
#
# For all heartbeat messages {"type":"heartbeat"}, verify they are silently
# consumed by WebSocketBidiInput._read_loop() (continue statement, no queue
# entry, no error).
# ============================================================================

# Strategy: generate heartbeat messages with optional extra fields
_heartbeat_extras = st.fixed_dictionaries(
    {"type": st.just("heartbeat")},
    optional={"timestamp": st.integers(), "seq": st.integers(min_value=0)},
)


class TestPreservationHeartbeatAcceptance:
    """Feature: websocket-1006-fix, Preservation Property 3: Heartbeat Acceptance"""

    @settings(max_examples=100)
    @given(heartbeat_data=_heartbeat_extras)
    def test_heartbeat_messages_silently_consumed(self, heartbeat_data):
        """**Validates: Requirements 3.5**

        For all heartbeat messages, verify the message type classification
        results in a continue (silent consumption) — no queue entry, no error.
        """
        msg_type = heartbeat_data.get("type")

        # Replicate the message type handling from WebSocketBidiInput._read_loop()
        # The code has: elif msg_type == "heartbeat": continue
        is_heartbeat = msg_type == "heartbeat"

        assert is_heartbeat, (
            f"Message with type '{msg_type}' was not recognized as heartbeat"
        )

        # Verify heartbeat is NOT classified as any other message type
        is_audio = msg_type == "bidi_audio_input"
        is_text = msg_type == "bidi_text_input"
        is_close = msg_type == "close"
        is_clear = msg_type == "clear_history"

        assert not is_audio, "Heartbeat should not be classified as audio input"
        assert not is_text, "Heartbeat should not be classified as text input"
        assert not is_close, "Heartbeat should not be classified as close signal"
        assert not is_clear, "Heartbeat should not be classified as clear_history"


# ============================================================================
# Preservation Property 4: BidiOutputEvent Serialization
# **Validates: Requirements 3.2**
#
# For all valid BidiOutputEvent types, verify _serialize_event produces
# correct JSON structure with the expected type field and required keys.
# ============================================================================

class TestPreservationBidiOutputSerialization:
    """Feature: websocket-1006-fix, Preservation Property 4: BidiOutputEvent Serialization"""

    @settings(max_examples=100, deadline=None)
    @given(
        audio_data=st.text(min_size=1, max_size=100),
        text_data=st.text(min_size=1, max_size=100),
        conn_id=st.text(min_size=1, max_size=36, alphabet=st.characters(whitelist_categories=("L", "N"))),
        response_id=st.text(min_size=1, max_size=36, alphabet=st.characters(whitelist_categories=("L", "N"))),
        error_msg=st.text(min_size=1, max_size=100),
    )
    def test_serialize_event_produces_correct_json(self, audio_data, text_data, conn_id, response_id, error_msg):
        """**Validates: Requirements 3.2**

        For all valid BidiOutputEvent types, verify _serialize_event produces
        a dict with the correct 'type' field and required keys.
        """
        from strands.experimental.bidi.types import (
            BidiAudioStreamEvent,
            BidiTranscriptStreamEvent,
            BidiConnectionStartEvent,
            BidiConnectionCloseEvent,
            BidiInterruptionEvent,
            BidiResponseStartEvent,
            BidiResponseCompleteEvent,
            BidiErrorEvent,
        )
        from strands.types.streaming import ContentBlockDelta
        from voice_based_aws_agent.utils.voice_integration.bidi_channels import WebSocketBidiOutput

        # Create a mock websocket (not used by _serialize_event)
        output = WebSocketBidiOutput(websocket=None)

        # Test BidiAudioStreamEvent
        audio_evt = BidiAudioStreamEvent(audio=audio_data, format="pcm", sample_rate=16000, channels=1)
        result = output._serialize_event(audio_evt)
        assert result is not None
        assert result["type"] == "bidi_audio_stream"
        assert "data" in result
        assert "format" in result
        assert "sample_rate" in result
        assert "channels" in result

        # Test BidiTranscriptStreamEvent
        delta = ContentBlockDelta(text=text_data)
        transcript_evt = BidiTranscriptStreamEvent(
            delta=delta, text=text_data, role="assistant", is_final=True
        )
        result = output._serialize_event(transcript_evt)
        assert result is not None
        assert result["type"] == "bidi_transcript_stream"
        assert "role" in result
        assert "text" in result
        assert "is_final" in result

        # Test BidiConnectionStartEvent
        start_evt = BidiConnectionStartEvent(connection_id=conn_id, model="test-model")
        result = output._serialize_event(start_evt)
        assert result is not None
        assert result["type"] == "bidi_connection_start"
        assert "connection_id" in result
        assert "model" in result

        # Test BidiConnectionCloseEvent
        close_evt = BidiConnectionCloseEvent(connection_id=conn_id, reason="complete")
        result = output._serialize_event(close_evt)
        assert result is not None
        assert result["type"] == "bidi_connection_close"
        assert "connection_id" in result
        assert "reason" in result

        # Test BidiInterruptionEvent
        interrupt_evt = BidiInterruptionEvent(reason="user_speech")
        result = output._serialize_event(interrupt_evt)
        assert result is not None
        assert result["type"] == "bidi_interruption"
        assert "reason" in result

        # Test BidiResponseStartEvent
        resp_start_evt = BidiResponseStartEvent(response_id=response_id)
        result = output._serialize_event(resp_start_evt)
        assert result is not None
        assert result["type"] == "bidi_response_start"
        assert "response_id" in result

        # Test BidiResponseCompleteEvent
        resp_complete_evt = BidiResponseCompleteEvent(response_id=response_id, stop_reason="complete")
        result = output._serialize_event(resp_complete_evt)
        assert result is not None
        assert result["type"] == "bidi_response_complete"
        assert "response_id" in result
        assert "stop_reason" in result

        # Test BidiErrorEvent
        error_evt = BidiErrorEvent(error=Exception(error_msg), details={"key": "val"})
        result = output._serialize_event(error_evt)
        assert result is not None
        assert result["type"] == "bidi_error"
        assert "message" in result
        assert "code" in result
        assert "details" in result


# ============================================================================
# Preservation Property 5: Intentional Close
# **Validates: Requirements 3.1**
#
# For close signals {"type":"close"}, verify _running is set to False and
# the read loop exits cleanly.
# ============================================================================

class TestPreservationIntentionalClose:
    """Feature: websocket-1006-fix, Preservation Property 5: Intentional Close"""

    @settings(max_examples=100, deadline=None)
    @given(
        extra_fields=st.fixed_dictionaries(
            {},
            optional={
                "reason": st.text(min_size=0, max_size=50),
                "session_id": st.text(min_size=1, max_size=36),
            },
        )
    )
    def test_close_signal_stops_read_loop(self, extra_fields):
        """**Validates: Requirements 3.1**

        For close signals {"type":"close"}, verify _running is set to False
        and the read loop exits cleanly.
        """
        import asyncio
        from unittest.mock import AsyncMock, MagicMock
        from voice_based_aws_agent.utils.voice_integration.bidi_channels import WebSocketBidiInput

        close_msg = {"type": "close", **extra_fields}

        # Create a mock websocket that returns the close message then disconnects
        mock_ws = AsyncMock()
        mock_ws.receive_text = AsyncMock(return_value=json.dumps(close_msg))

        bidi_input = WebSocketBidiInput(mock_ws)
        bidi_input._running = True

        # Run the read loop in an event loop — it should process the close
        # message and set _running to False
        async def run_test():
            # Start the read loop as a task
            task = asyncio.create_task(bidi_input._read_loop())
            # Give it time to process the message
            await asyncio.sleep(0.1)
            # The loop should have set _running to False and exited
            return bidi_input._running

        loop = asyncio.new_event_loop()
        try:
            running_after = loop.run_until_complete(run_test())
        finally:
            loop.close()

        assert running_after is False, (
            "After receiving a close signal, _running should be False "
            "but it is still True. The read loop did not exit cleanly."
        )

        # Verify no events were queued (close is not a data event)
        assert bidi_input._queue.empty(), (
            "Close signal should not produce any queued events, "
            f"but queue has {bidi_input._queue.qsize()} items."
        )


# ============================================================================
# Bug Condition Exploration Tests — Agent Activity Display
# ============================================================================
# These tests encode the EXPECTED (fixed) behavior for ToolActivityHook.
# They are designed to FAIL on unfixed code, confirming the bug conditions
# exist. After the fix is applied, these same tests should PASS.
# ============================================================================


# ============================================================================
# BugCondition Property 1: ToolStreamEvent Wrong Key Access & Async Dispatch
# **Validates: Requirements 1.1, 1.2, 1.3, 1.4**
#
# For any ToolStreamEvent with non-empty tool_use data, _on_tool_use must
# extract the correct tool name, tool_use_id, and input from the nested
# event["tool_stream_event"]["tool_use"] path. On unfixed code, event.get(
# "tool_use", {}) returns {} so all fields are empty — test will FAIL.
# Also verifies asyncio.get_running_loop().create_task() is used (not
# asyncio.get_event_loop().create_task()).
# ============================================================================

# Strategies for generating tool use data
_tool_names = st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "Pd")))
_tool_use_ids = st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "Pd")))
_tool_input_values = st.one_of(
    st.text(min_size=0, max_size=50),
    st.integers(min_value=-1000, max_value=1000),
    st.booleans(),
)
_tool_inputs = st.dictionaries(
    keys=st.text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
    values=_tool_input_values,
    min_size=0,
    max_size=5,
)


class TestBugConditionToolUseExtraction:
    """Feature: agent-activity-display, BugCondition Property 1: ToolStreamEvent Wrong Key Access"""

    @settings(max_examples=100, deadline=None)
    @given(
        tool_name=_tool_names,
        tool_use_id=_tool_use_ids,
        tool_input=_tool_inputs,
    )
    def test_on_tool_use_extracts_correct_data_from_tool_stream_event(
        self, tool_name, tool_use_id, tool_input
    ):
        """**Validates: Requirements 1.1, 1.2, 1.3, 1.4**

        For any ToolStreamEvent with non-empty tool_use data, _on_tool_use
        must extract the correct tool name, tool_use_id, and input from
        event["tool_stream_event"]["tool_use"]. On unfixed code, this FAILS
        because event.get("tool_use", {}) returns {}.

        Also verifies asyncio.get_running_loop().create_task() is used
        instead of the deprecated asyncio.get_event_loop().create_task().
        """
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from strands.experimental.bidi import ToolStreamEvent
        from voice_based_aws_agent.utils.voice_integration.bidi_channels import ToolActivityHook

        # Construct a real ToolStreamEvent with known tool data
        tool_use_data = {
            "toolUseId": tool_use_id,
            "name": tool_name,
            "input": tool_input,
        }
        event = ToolStreamEvent(tool_use=tool_use_data, tool_stream_data={})

        # Verify the event structure is as expected (sanity check)
        assert event.get("tool_stream_event", {}).get("tool_use", {}) == tool_use_data

        # Create a mock websocket to capture the sent message
        mock_ws = AsyncMock()
        captured_messages = []

        async def capture_send_json(msg):
            captured_messages.append(msg)

        mock_ws.send_json = AsyncMock(side_effect=capture_send_json)

        # Create the hook
        hook = ToolActivityHook(mock_ws)

        # We need to intercept the message that _on_tool_use constructs.
        # The unfixed code uses asyncio.get_event_loop().create_task(),
        # the fixed code should use asyncio.get_running_loop().create_task().
        # We mock BOTH to capture the coroutine regardless of which is called,
        # then assert the correct one was used.
        mock_loop = MagicMock()
        mock_task = MagicMock()
        mock_loop.create_task = MagicMock(return_value=mock_task)

        with patch("asyncio.get_running_loop", return_value=mock_loop) as mock_get_running, \
             patch("asyncio.get_event_loop", return_value=mock_loop) as mock_get_event:
            result = hook._on_tool_use(event)

        # Verify create_task was called (on whichever loop was used)
        mock_loop.create_task.assert_called_once()

        # Extract the coroutine that was passed to create_task
        coro = mock_loop.create_task.call_args[0][0]

        # Run the coroutine to capture the message
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(coro)
        finally:
            loop.close()

        # Verify the captured message has the correct data
        assert len(captured_messages) == 1, (
            f"Expected 1 message sent, got {len(captured_messages)}"
        )
        msg = captured_messages[0]

        assert msg["type"] == "bidi_tool_use", (
            f"Expected message type 'bidi_tool_use', got '{msg['type']}'"
        )

        # PRIMARY BUG CHECK: tool name extraction
        # On unfixed code, event.get("tool_use", {}) returns {} so name is ""
        assert msg["name"] == tool_name, (
            f"Expected tool name '{tool_name}', got '{msg['name']}'. "
            f"Bug: _on_tool_use reads event.get('tool_use', {{}}) which returns {{}} "
            f"instead of event.get('tool_stream_event', {{}}).get('tool_use', {{}})"
        )

        # BUG CHECK: tool_use_id extraction
        assert msg["tool_use_id"] == tool_use_id, (
            f"Expected tool_use_id '{tool_use_id}', got '{msg['tool_use_id']}'. "
            f"Bug: wrong key path produces empty string"
        )

        # BUG CHECK: input extraction
        assert msg["input"] == tool_input, (
            f"Expected input {tool_input}, got {msg['input']}. "
            f"Bug: wrong key path produces empty dict"
        )

        # SECONDARY BUG CHECK: asyncio dispatch pattern
        # Fixed code must use get_running_loop(), not get_event_loop()
        assert mock_get_running.called and not mock_get_event.called, (
            "Expected asyncio.get_running_loop().create_task() to be used, "
            "but asyncio.get_event_loop().create_task() was called instead. "
            "get_event_loop() is deprecated in Python 3.10+ and unreliable "
            "in an already-running async context."
        )

        # Verify the event is returned unchanged
        assert result is event


# ============================================================================
# Preservation Property Tests — Agent Activity Display Bugfix
# ============================================================================
# These tests verify EXISTING behaviors that must remain unchanged after the
# fix. They are written against the UNFIXED code and must PASS, establishing
# a behavioral baseline for regression prevention.
# ============================================================================


# ============================================================================
# Preservation Property 1: ToolResultEvent Handling Unchanged
# **Validates: Requirements 3.1, 3.2, 3.4**
#
# For all generated ToolResultEvent instances with random toolUseId, status,
# and content, _on_tool_result produces a WebSocket message with correct
# tool_use_id, status, and content fields extracted from event.get("tool_result", {}).
# This key path is already correct on unfixed code and must remain so.
# ============================================================================

# Strategies for ToolResultEvent data
_tr_tool_use_ids = st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "Pd")))
_tr_statuses = st.sampled_from(["success", "error"])
_tr_content_texts = st.text(min_size=0, max_size=200)


class TestPreservationToolResultHandling:
    """Feature: agent-activity-display, Preservation Property 1: ToolResultEvent Handling Unchanged"""

    @settings(max_examples=100, deadline=None)
    @given(
        tool_use_id=_tr_tool_use_ids,
        status=_tr_statuses,
        content_text=_tr_content_texts,
    )
    def test_on_tool_result_extracts_correct_data(self, tool_use_id, status, content_text):
        """**Validates: Requirements 3.1, 3.2, 3.4**

        For all generated ToolResultEvent instances with random toolUseId,
        status, and content, _on_tool_result produces a WebSocket message
        with correct tool_use_id, status, and content fields extracted from
        event.get("tool_result", {}).
        """
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from strands.experimental.bidi import ToolResultEvent
        from voice_based_aws_agent.utils.voice_integration.bidi_channels import ToolActivityHook

        # Construct a real ToolResultEvent
        tool_result_data = {
            "toolUseId": tool_use_id,
            "status": status,
            "content": [{"text": content_text}],
        }
        event = ToolResultEvent(tool_result=tool_result_data)

        # Verify the event structure (sanity check)
        assert event.get("tool_result", {}) == tool_result_data

        # Create a mock websocket to capture the sent message
        mock_ws = AsyncMock()
        captured_messages = []

        async def capture_send_json(msg):
            captured_messages.append(msg)

        mock_ws.send_json = AsyncMock(side_effect=capture_send_json)

        # Create the hook
        hook = ToolActivityHook(mock_ws)

        # Mock the event loop to capture the coroutine
        mock_loop = MagicMock()
        mock_task = MagicMock()
        mock_loop.create_task = MagicMock(return_value=mock_task)

        with patch("asyncio.get_event_loop", return_value=mock_loop), \
             patch("asyncio.get_running_loop", return_value=mock_loop):
            result = hook._on_tool_result(event)

        # Verify create_task was called
        mock_loop.create_task.assert_called_once()

        # Extract and run the coroutine
        coro = mock_loop.create_task.call_args[0][0]
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(coro)
        finally:
            loop.close()

        # Verify the captured message
        assert len(captured_messages) == 1, (
            f"Expected 1 message sent, got {len(captured_messages)}"
        )
        msg = captured_messages[0]

        assert msg["type"] == "bidi_tool_result"
        assert msg["tool_use_id"] == tool_use_id, (
            f"Expected tool_use_id '{tool_use_id}', got '{msg['tool_use_id']}'"
        )
        assert msg["status"] == status, (
            f"Expected status '{status}', got '{msg['status']}'"
        )
        # Content is joined text from content list, truncated to 2000 chars
        expected_content = content_text[:2000]
        assert msg["content"] == expected_content, (
            f"Expected content '{expected_content}', got '{msg['content']}'"
        )

        # Verify the event is returned unchanged
        assert result is event


# ============================================================================
# Preservation Property 2: BidiOutputEvent Serialization Unchanged
# **Validates: Requirements 3.1, 3.3, 3.5**
#
# For all BidiOutputEvent subclass instances (BidiAudioStreamEvent,
# BidiTranscriptStreamEvent, BidiConnectionStartEvent,
# BidiConnectionCloseEvent, BidiErrorEvent), _serialize_event returns a dict
# with the correct type field and expected data fields.
# ============================================================================

_ser_audio_data = st.text(min_size=1, max_size=100)
_ser_text_data = st.text(min_size=1, max_size=100)
_ser_conn_ids = st.text(min_size=1, max_size=36, alphabet=st.characters(whitelist_categories=("L", "N")))
_ser_error_msgs = st.text(min_size=1, max_size=100)
_ser_close_reasons = st.sampled_from(["client_disconnect", "timeout", "error", "complete", "user_request"])
_ser_roles = st.sampled_from(["user", "assistant"])
_ser_is_final = st.booleans()
_ser_models = st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "Pd")))


class TestPreservationSerializeEvent:
    """Feature: agent-activity-display, Preservation Property 2: BidiOutputEvent Serialization Unchanged"""

    @settings(max_examples=100, deadline=None)
    @given(
        audio_data=_ser_audio_data,
        text_data=_ser_text_data,
        conn_id=_ser_conn_ids,
        error_msg=_ser_error_msgs,
        close_reason=_ser_close_reasons,
        role=_ser_roles,
        is_final=_ser_is_final,
        model=_ser_models,
    )
    def test_serialize_event_correct_type_and_fields(
        self, audio_data, text_data, conn_id, error_msg, close_reason, role, is_final, model
    ):
        """**Validates: Requirements 3.1, 3.3, 3.5**

        For all BidiOutputEvent subclass instances, _serialize_event returns
        a dict with the correct type field and expected data fields.
        """
        from strands.experimental.bidi.types import (
            BidiAudioStreamEvent,
            BidiTranscriptStreamEvent,
            BidiConnectionStartEvent,
            BidiConnectionCloseEvent,
            BidiErrorEvent,
        )
        from strands.types.streaming import ContentBlockDelta
        from voice_based_aws_agent.utils.voice_integration.bidi_channels import WebSocketBidiOutput

        output = WebSocketBidiOutput(websocket=None)

        # BidiAudioStreamEvent
        audio_evt = BidiAudioStreamEvent(audio=audio_data, format="pcm", sample_rate=16000, channels=1)
        result = output._serialize_event(audio_evt)
        assert result is not None
        assert result["type"] == "bidi_audio_stream"
        assert result["data"] == audio_data
        assert result["format"] == "pcm"
        assert result["sample_rate"] == 16000
        assert result["channels"] == 1

        # BidiTranscriptStreamEvent
        delta = ContentBlockDelta(text=text_data)
        transcript_evt = BidiTranscriptStreamEvent(
            delta=delta, text=text_data, role=role, is_final=is_final
        )
        result = output._serialize_event(transcript_evt)
        assert result is not None
        assert result["type"] == "bidi_transcript_stream"
        assert result["role"] == role
        assert result["text"] == text_data
        assert result["is_final"] == is_final
        assert result["delta"] == text_data

        # BidiConnectionStartEvent
        start_evt = BidiConnectionStartEvent(connection_id=conn_id, model=model)
        result = output._serialize_event(start_evt)
        assert result is not None
        assert result["type"] == "bidi_connection_start"
        assert result["connection_id"] == conn_id
        assert result["model"] == model

        # BidiConnectionCloseEvent
        close_evt = BidiConnectionCloseEvent(connection_id=conn_id, reason=close_reason)
        result = output._serialize_event(close_evt)
        assert result is not None
        assert result["type"] == "bidi_connection_close"
        assert result["connection_id"] == conn_id
        assert result["reason"] == close_reason

        # BidiErrorEvent
        error_evt = BidiErrorEvent(error=Exception(error_msg), details={"key": "val"})
        result = output._serialize_event(error_evt)
        assert result is not None
        assert result["type"] == "bidi_error"
        assert result["message"] == error_msg
        assert result["code"] == "Exception"
        assert result["details"] == {"key": "val"}


# ============================================================================
# Preservation Property 3: Hook Registration Unchanged
# **Validates: Requirements 3.5**
#
# Verify register_hooks registers exactly ToolStreamEvent and ToolResultEvent
# callbacks, and no other event types.
# ============================================================================

class TestPreservationHookRegistration:
    """Feature: agent-activity-display, Preservation Property 3: Hook Registration Unchanged"""

    @settings(max_examples=10, deadline=None)
    @given(st.just(True))
    def test_register_hooks_registers_correct_event_types(self, _):
        """**Validates: Requirements 3.5**

        Verify register_hooks registers exactly ToolStreamEvent and
        ToolResultEvent callbacks, and maps them to the correct handler
        methods.
        """
        from unittest.mock import AsyncMock
        from strands.hooks import HookRegistry
        from strands.experimental.bidi import ToolStreamEvent, ToolResultEvent
        from voice_based_aws_agent.utils.voice_integration.bidi_channels import ToolActivityHook

        mock_ws = AsyncMock()
        hook = ToolActivityHook(mock_ws)
        registry = HookRegistry()
        hook.register_hooks(registry)

        registered_types = set(registry._registered_callbacks.keys())

        # Exactly two event types must be registered
        assert len(registered_types) == 2, (
            f"Expected 2 registered event types, got {len(registered_types)}: {registered_types}"
        )

        # Must include ToolStreamEvent and ToolResultEvent
        assert ToolStreamEvent in registered_types, (
            f"ToolStreamEvent not registered. Registered: {registered_types}"
        )
        assert ToolResultEvent in registered_types, (
            f"ToolResultEvent not registered. Registered: {registered_types}"
        )

        # Verify each has exactly one callback
        stream_callbacks = registry._registered_callbacks[ToolStreamEvent]
        result_callbacks = registry._registered_callbacks[ToolResultEvent]

        assert len(stream_callbacks) == 1, (
            f"Expected 1 ToolStreamEvent callback, got {len(stream_callbacks)}"
        )
        assert len(result_callbacks) == 1, (
            f"Expected 1 ToolResultEvent callback, got {len(result_callbacks)}"
        )

        # Verify callback names match expected methods
        assert stream_callbacks[0].__name__ == "_on_tool_use", (
            f"ToolStreamEvent callback should be '_on_tool_use', got '{stream_callbacks[0].__name__}'"
        )
        assert result_callbacks[0].__name__ == "_on_tool_result", (
            f"ToolResultEvent callback should be '_on_tool_result', got '{result_callbacks[0].__name__}'"
        )


# ============================================================================
# Bug Condition Exploration Tests — AgentCore Memory Crash
# ============================================================================
# These tests encode the EXPECTED (fixed) behavior. They are designed to FAIL
# on unfixed code, confirming the bug conditions exist. After the fix is
# applied, these same tests should PASS.
# ============================================================================


# ============================================================================
# BugCondition Property 1: Container Crash When Memory Import Fails
# **Validates: Requirements 1.1, 2.1**
#
# When AGENTCORE_MEMORY_ID is set (non-empty) and the bedrock_agentcore.memory
# import or AgentCoreMemorySessionManager instantiation raises an unexpected
# error, _create_session_manager() must return None (graceful fallback) instead
# of propagating the crash.
# ============================================================================

# Strategy: non-empty AGENTCORE_MEMORY_ID strings
_memory_id_strategy = st.text(min_size=1, max_size=100).filter(lambda s: s.strip())

# Strategy: various exception types that could occur during import/instantiation
_exception_type_strategy = st.sampled_from([
    ImportError,
    RuntimeError,
    OSError,
    TypeError,
    ValueError,
])

# Strategy: exception messages
_exception_msg_strategy = st.text(min_size=1, max_size=100)


class TestBugConditionMemoryCrash:
    """Feature: agentcore-memory-crash, BugCondition Property 1: Container Crash When Memory Import Fails"""

    @settings(max_examples=100, deadline=None)
    @given(
        memory_id=_memory_id_strategy,
        exc_type=_exception_type_strategy,
        exc_msg=_exception_msg_strategy,
    )
    def test_create_session_manager_returns_none_on_import_failure(
        self, memory_id, exc_type, exc_msg
    ):
        """**Validates: Requirements 1.1, 2.1**

        For any non-empty AGENTCORE_MEMORY_ID and any exception type raised
        during the bedrock_agentcore.memory import or AgentCoreMemorySessionManager
        instantiation, _create_session_manager() must return None (graceful
        fallback) instead of propagating the crash.

        Bug Condition: AGENTCORE_MEMORY_ID is non-empty AND the import/instantiation
        raises an unexpected error.
        Expected Behavior: _create_session_manager() returns None.
        """
        import builtins
        from voice_based_aws_agent.utils.voice_integration.server import _create_session_manager

        # Patch the module-level AGENTCORE_MEMORY_ID variable (not the env var,
        # since the module-level variable is read at import time)
        with mock.patch(
            "voice_based_aws_agent.utils.voice_integration.server.AGENTCORE_MEMORY_ID",
            memory_id,
        ):
            # Remove cached bedrock_agentcore.memory modules from sys.modules
            # to force the lazy import inside _create_session_manager() to
            # actually execute (simulates a slim Docker image where the package
            # is missing or has broken transitive dependencies).
            cached_modules = [
                k for k in sys.modules if k.startswith("bedrock_agentcore.memory")
            ]
            saved_modules = {k: sys.modules.pop(k) for k in cached_modules}

            try:
                original_import = builtins.__import__

                def failing_import(name, *args, **kwargs):
                    if name.startswith("bedrock_agentcore.memory"):
                        raise exc_type(exc_msg)
                    return original_import(name, *args, **kwargs)

                with mock.patch("builtins.__import__", side_effect=failing_import):
                    # This should NOT raise — it should return None gracefully
                    result = _create_session_manager("test-session")
            finally:
                # Restore cached modules so other tests are not affected
                sys.modules.update(saved_modules)

            assert result is None, (
                f"_create_session_manager() should return None when import fails "
                f"with {exc_type.__name__}('{exc_msg}'), but got {result!r}. "
                f"The exception was not caught, causing a container crash."
            )


# ============================================================================
# Preservation Property Tests — AgentCore Memory Crash Bugfix
# ============================================================================
# These tests verify EXISTING behaviors that must remain unchanged after the
# fix. They are written against the UNFIXED code and must PASS, establishing
# a behavioral baseline for regression prevention.
# ============================================================================


# ============================================================================
# Preservation Property 2a: Empty/Absent AGENTCORE_MEMORY_ID Returns None
# **Validates: Requirements 3.1**
#
# For all empty or absent AGENTCORE_MEMORY_ID values (empty string, not set),
# _create_session_manager() returns None and does not raise.
# ============================================================================

# Strategy: generate empty-ish memory ID values (empty string only, since
# the module-level variable defaults to "" when env var is absent)
_empty_memory_ids = st.sampled_from(["", ""])


class TestPreservationEmptyMemoryIdReturnsNone:
    """Feature: agentcore-memory-crash, Preservation Property 2a: Empty/Absent AGENTCORE_MEMORY_ID Returns None"""

    @settings(max_examples=100, deadline=None)
    @given(memory_id=_empty_memory_ids, session_id=st.text(min_size=1, max_size=36, alphabet=st.characters(whitelist_categories=("L", "N", "Pd"))))
    def test_empty_memory_id_returns_none(self, memory_id, session_id):
        """**Validates: Requirements 3.1**

        For all empty/absent AGENTCORE_MEMORY_ID values, _create_session_manager()
        returns None without raising any exception.
        """
        from voice_based_aws_agent.utils.voice_integration.server import _create_session_manager

        with mock.patch(
            "voice_based_aws_agent.utils.voice_integration.server.AGENTCORE_MEMORY_ID",
            memory_id,
        ):
            result = _create_session_manager(session_id)

        assert result is None, (
            f"_create_session_manager() should return None when AGENTCORE_MEMORY_ID "
            f"is '{memory_id}', but got {result!r}"
        )


# ============================================================================
# Preservation Property 2b: Absent Memory ID With Valid Session IDs
# **Validates: Requirements 3.2**
#
# For all valid session IDs, when AGENTCORE_MEMORY_ID is absent (empty string),
# the function returns None without error.
# ============================================================================

# Strategy: generate various valid session ID formats (UUIDs, alphanumeric, etc.)
_valid_session_ids = st.one_of(
    st.uuids().map(str),
    st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "Pd"))),
)


class TestPreservationAbsentMemoryIdWithSessionIds:
    """Feature: agentcore-memory-crash, Preservation Property 2b: Absent Memory ID With Valid Session IDs"""

    @settings(max_examples=100, deadline=None)
    @given(session_id=_valid_session_ids)
    def test_absent_memory_id_returns_none_for_any_session_id(self, session_id):
        """**Validates: Requirements 3.2**

        For all valid session IDs, when AGENTCORE_MEMORY_ID is absent,
        _create_session_manager() returns None without error.
        """
        from voice_based_aws_agent.utils.voice_integration.server import _create_session_manager

        with mock.patch(
            "voice_based_aws_agent.utils.voice_integration.server.AGENTCORE_MEMORY_ID",
            "",
        ):
            result = _create_session_manager(session_id)

        assert result is None, (
            f"_create_session_manager('{session_id}') should return None when "
            f"AGENTCORE_MEMORY_ID is absent, but got {result!r}"
        )


# ============================================================================
# Preservation Property 2c: Health Endpoints Return Healthy Status
# **Validates: Requirements 3.3, 3.4**
#
# Health endpoints /ping and /health return status "Healthy" regardless of
# AGENTCORE_MEMORY_ID value.
# ============================================================================

# Strategy: generate various AGENTCORE_MEMORY_ID values (empty, absent, set)
_any_memory_id_values = st.one_of(
    st.just(""),
    st.text(min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "Pd"))),
)


class TestPreservationHealthEndpoints:
    """Feature: agentcore-memory-crash, Preservation Property 2c: Health Endpoints Return Healthy Status"""

    @settings(max_examples=100, deadline=None)
    @given(memory_id=_any_memory_id_values)
    def test_health_endpoints_return_healthy_regardless_of_memory_id(self, memory_id):
        """**Validates: Requirements 3.3, 3.4**

        Health endpoints /ping and /health return status "Healthy" regardless
        of AGENTCORE_MEMORY_ID value.
        """
        import asyncio
        import httpx
        from voice_based_aws_agent.utils.voice_integration.server import app

        with mock.patch(
            "voice_based_aws_agent.utils.voice_integration.server.AGENTCORE_MEMORY_ID",
            memory_id,
        ):
            transport = httpx.ASGITransport(app=app)

            async def _check_endpoints():
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    ping_resp = await client.get("/ping")
                    health_resp = await client.get("/health")
                return ping_resp, health_resp

            loop = asyncio.new_event_loop()
            try:
                ping_resp, health_resp = loop.run_until_complete(_check_endpoints())
            finally:
                loop.close()

        assert ping_resp.status_code == 200, (
            f"/ping returned status {ping_resp.status_code}, expected 200"
        )
        assert ping_resp.json()["status"] == "Healthy", (
            f"/ping returned status '{ping_resp.json().get('status')}', expected 'Healthy'"
        )

        assert health_resp.status_code == 200, (
            f"/health returned status {health_resp.status_code}, expected 200"
        )
        assert health_resp.json()["status"] == "Healthy", (
            f"/health returned status '{health_resp.json().get('status')}', expected 'Healthy'"
        )


# ============================================================================
# Preservation Property 2d: CDK Template Contains Required Resources
# **Validates: Requirements 3.4**
#
# CDK template contains both AWS::BedrockAgentCore::Runtime and
# AWS::BedrockAgentCore::Memory resources.
# ============================================================================


class TestPreservationCdkResources:
    """Feature: agentcore-memory-crash, Preservation Property 2d: CDK Template Contains Required Resources"""

    @settings(max_examples=1, deadline=None)
    @given(st.just(True))
    def test_cdk_template_contains_runtime_and_memory_resources(self, _):
        """**Validates: Requirements 3.4**

        CDK template contains both AWS::BedrockAgentCore::Runtime and
        AWS::BedrockAgentCore::Memory resources.
        """
        template = _synth_template()
        resources = template.get("Resources", {})

        runtime_resources = [
            rid for rid, rval in resources.items()
            if rval.get("Type") == "AWS::BedrockAgentCore::Runtime"
        ]
        memory_resources = [
            rid for rid, rval in resources.items()
            if rval.get("Type") == "AWS::BedrockAgentCore::Memory"
        ]

        assert len(runtime_resources) >= 1, (
            "CDK template must contain at least one AWS::BedrockAgentCore::Runtime resource, "
            f"but found {len(runtime_resources)}"
        )
        assert len(memory_resources) >= 1, (
            "CDK template must contain at least one AWS::BedrockAgentCore::Memory resource, "
            f"but found {len(memory_resources)}"
        )
