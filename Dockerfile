# Base image pinned to the multi-arch manifest digest of python:3.12-slim for
# reproducible, auditable builds (Finding DEP-03). To update the pin, run:
#   docker buildx imagetools inspect python:3.12-slim
FROM python:3.12-slim@sha256:d764629ce0ddd8c71fd371e9901efb324a95789d2315a47db7e4d27e78f1b0e9 AS builder
RUN pip install --no-cache uv
WORKDIR /app
COPY pyproject.toml uv.lock* ./
RUN uv sync --frozen --no-dev
COPY src/voice_based_aws_agent ./src/voice_based_aws_agent

FROM python:3.12-slim@sha256:d764629ce0ddd8c71fd371e9901efb324a95789d2315a47db7e4d27e78f1b0e9
WORKDIR /app

# Create a dedicated non-root user/group (Finding C-01). Running as a non-root
# user limits the blast radius of any code-execution vulnerability.
RUN groupadd --system --gid 1001 appuser \
    && useradd --system --uid 1001 --gid appuser --no-create-home --shell /usr/sbin/nologin appuser

# Copy build artifacts owned by the non-root user.
COPY --from=builder --chown=appuser:appuser /app/.venv /app/.venv
COPY --from=builder --chown=appuser:appuser /app/src /app/src
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH="/app/src"

# Drop privileges: all subsequent instructions and the container runtime run as appuser.
USER appuser

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/ping')"
CMD ["opentelemetry-instrument", "uvicorn", "voice_based_aws_agent.utils.voice_integration.server:app", "--host", "0.0.0.0", "--port", "8080"]
