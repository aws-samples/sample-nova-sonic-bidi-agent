#!/usr/bin/env python3
"""CDK application entry point for the Voice Assistant AgentCore deployment."""

import aws_cdk as cdk

from stacks.voice_assistant_stack import VoiceAssistantStack


app = cdk.App()

# Read context variables for stack configuration
environment = app.node.try_get_context("environment") or "dev"
project_name = app.node.try_get_context("project_name") or "voice-assistant"
region = app.node.try_get_context("region") or "us-east-1"

stack = VoiceAssistantStack(
    app,
    f"{project_name}-{environment}",
    env=cdk.Environment(region=region),
)

# Apply tags to all resources (sub-task 1.4)
cdk.Tags.of(app).add("Project", project_name)
cdk.Tags.of(app).add("Environment", environment)
cdk.Tags.of(app).add("ManagedBy", "cdk")

app.synth()
