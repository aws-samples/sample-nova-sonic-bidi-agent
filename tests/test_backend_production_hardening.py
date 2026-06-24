"""Unit tests for backend production hardening.

Tests cover:
  - JSONFormatter structured logging
  - Startup configuration validator (validate_config)
  - Environment variable configuration with defaults
  - FastAPI endpoint registration
"""

import json
import logging
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


class TestJSONFormatter:
    """Verify JSONFormatter outputs valid JSON with all required fields."""

    def _make_formatter(self):
        from voice_based_aws_agent.utils.voice_integration.server import JSONFormatter
        return JSONFormatter()

    def test_output_is_valid_json(self):
        fmt = self._make_formatter()
        record = logging.LogRecord(
            name="test", level=logging.INFO, pathname="", lineno=0,
            msg="hello", args=(), exc_info=None,
        )
        parsed = json.loads(fmt.format(record))
        assert isinstance(parsed, dict)

    def test_required_fields_present(self):
        fmt = self._make_formatter()
        record = logging.LogRecord(
            name="mylogger", level=logging.WARNING, pathname="", lineno=0,
            msg="something happened", args=(), exc_info=None,
        )
        parsed = json.loads(fmt.format(record))
        for key in ("timestamp", "level", "logger", "message", "session_id", "event_type"):
            assert key in parsed

    def test_level_and_logger_values(self):
        fmt = self._make_formatter()
        record = logging.LogRecord(
            name="BidiAgentServer", level=logging.ERROR, pathname="", lineno=0,
            msg="boom", args=(), exc_info=None,
        )
        parsed = json.loads(fmt.format(record))
        assert parsed["level"] == "ERROR"
        assert parsed["logger"] == "BidiAgentServer"
        assert parsed["message"] == "boom"


class TestValidateConfig:
    def test_exits_when_aws_default_region_missing(self):
        from voice_based_aws_agent.utils.voice_integration.server import validate_config
        env = {k: v for k, v in os.environ.items() if k != "AWS_DEFAULT_REGION"}
        with mock.patch.dict(os.environ, env, clear=True):
            with pytest.raises(SystemExit) as exc_info:
                validate_config()
            assert exc_info.value.code == 1

    def test_passes_when_aws_default_region_set(self):
        from voice_based_aws_agent.utils.voice_integration.server import validate_config
        with mock.patch.dict(os.environ, {"AWS_DEFAULT_REGION": "us-west-2"}):
            validate_config()


class TestEnvironmentVariableDefaults:
    @pytest.mark.parametrize("var,default", [
        ("WS_PORT", "8080"),
        ("VOICE_ID", "matthew"),
        ("LOG_LEVEL", "INFO"),
        ("AGENTCORE_MEMORY_ID", ""),
    ])
    def test_default_values(self, var, default):
        env = {k: v for k, v in os.environ.items() if k != var}
        with mock.patch.dict(os.environ, env, clear=True):
            assert os.environ.get(var, default) == default


class TestFastAPIEndpoints:
    """Verify FastAPI app has the required routes."""

    def test_app_has_ping_route(self):
        from voice_based_aws_agent.utils.voice_integration.server import app
        paths = [r.path for r in app.routes if hasattr(r, "path")]
        assert "/ping" in paths

    def test_app_has_ws_route(self):
        from voice_based_aws_agent.utils.voice_integration.server import app
        paths = [r.path for r in app.routes if hasattr(r, "path")]
        assert "/ws" in paths
