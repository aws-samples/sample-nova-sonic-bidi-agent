"""Unit tests for CDK stack and backend configuration.

Covers:
  - CDK synth: expected resources exist
  - Health check endpoints (/ping, /health)
  - Dockerfile validation
  - Alarm configurations
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "cdk"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import aws_cdk as cdk
from stacks.voice_assistant_stack import VoiceAssistantStack

DOCKERFILE_PATH = os.path.join(os.path.dirname(__file__), "..", "Dockerfile")


@pytest.fixture(scope="module")
def template():
    """Synthesize the VoiceAssistantStack and return the CF template."""
    app = cdk.App(context={
        "environment": "test",
        "project_name": "voice-assistant",
        "region": "us-east-1",
        "alarm_sns_email": "",
        "project_tag_key": "Project",
        "project_tag_value": "voice-assistant",
        "alarm_error_rate_threshold": 5,
        "ecr_repo_name": "voice-assistant-backend",
    })
    stack = VoiceAssistantStack(app, "TestStack", env=cdk.Environment(region="us-east-1"))
    cdk.Tags.of(app).add("Project", "voice-assistant")
    cdk.Tags.of(app).add("Environment", "test")
    cdk.Tags.of(app).add("ManagedBy", "cdk")
    assembly = app.synth()
    return assembly.get_stack_by_name("TestStack").template


@pytest.fixture(scope="module")
def dockerfile_content():
    with open(DOCKERFILE_PATH) as f:
        return f.read()


def _resources_of_type(tmpl, resource_type):
    return [
        (lid, res.get("Properties", {}))
        for lid, res in tmpl.get("Resources", {}).items()
        if res.get("Type") == resource_type
    ]


# --- CDK resource existence ---

class TestCdkSynthExpectedResources:
    def test_agentcore_runtime_exists(self, template):
        runtimes = _resources_of_type(template, "AWS::BedrockAgentCore::Runtime")
        assert len(runtimes) >= 1

    def test_iam_role_for_agentcore_exists(self, template):
        roles = _resources_of_type(template, "AWS::IAM::Role")
        agentcore_roles = [
            (lid, props) for lid, props in roles
            if "bedrock-agentcore.amazonaws.com" in json.dumps(props.get("AssumeRolePolicyDocument", {}))
        ]
        assert len(agentcore_roles) >= 1

    def test_cloudwatch_dashboard_exists(self, template):
        assert len(_resources_of_type(template, "AWS::CloudWatch::Dashboard")) >= 1

    def test_sns_topic_exists(self, template):
        assert len(_resources_of_type(template, "AWS::SNS::Topic")) >= 1

    def test_log_group_exists(self, template):
        assert len(_resources_of_type(template, "AWS::Logs::LogGroup")) >= 1

    def test_no_api_gateway(self, template):
        """API Gateway should not be in the stack — frontend connects directly to AgentCore."""
        assert len(_resources_of_type(template, "AWS::ApiGatewayV2::Api")) == 0


# --- Health check endpoints ---

class TestHealthEndpoints:
    def test_ping_endpoint_exists(self):
        from voice_based_aws_agent.utils.voice_integration.server import app
        routes = [r.path for r in app.routes if hasattr(r, "path")]
        assert "/ping" in routes

    def test_health_endpoint_exists(self):
        from voice_based_aws_agent.utils.voice_integration.server import app
        routes = [r.path for r in app.routes if hasattr(r, "path")]
        assert "/health" in routes

    def test_ws_endpoint_exists(self):
        from voice_based_aws_agent.utils.voice_integration.server import app
        routes = [r.path for r in app.routes if hasattr(r, "path")]
        assert "/ws" in routes


# --- Dockerfile validation ---

class TestDockerfileValidation:
    def test_python_312_base_image(self, dockerfile_content):
        assert "python:3.12-slim" in dockerfile_content

    def test_uv_for_dependency_install(self, dockerfile_content):
        assert "uv sync" in dockerfile_content

    def test_expose_8080(self, dockerfile_content):
        assert "EXPOSE 8080" in dockerfile_content

    def test_healthcheck_pings(self, dockerfile_content):
        assert "HEALTHCHECK" in dockerfile_content
        assert "/ping" in dockerfile_content

    def test_uses_uvicorn(self, dockerfile_content):
        assert "uvicorn" in dockerfile_content

    def test_arm64_not_hardcoded_in_dockerfile(self, dockerfile_content):
        """Platform is set at build time via --platform flag, not in Dockerfile."""
        assert "--platform" not in dockerfile_content


# --- Alarm configurations ---

class TestAlarmConfigurations:
    def _get_alarms(self, template):
        return {lid: props for lid, props in _resources_of_type(template, "AWS::CloudWatch::Alarm")}

    def test_agentcore_error_rate_alarm_exists(self, template):
        alarms = self._get_alarms(template)
        assert any("error" in lid.lower() or "ErrorRate" in lid for lid in alarms)

    def test_error_rate_threshold_is_5(self, template):
        alarms = self._get_alarms(template)
        found = any(props.get("Threshold") == 5 for props in alarms.values())
        assert found

    def test_all_alarms_have_sns_actions(self, template):
        alarms = self._get_alarms(template)
        for lid, props in alarms.items():
            assert len(props.get("AlarmActions", [])) >= 1, f"Alarm {lid} has no SNS actions"
