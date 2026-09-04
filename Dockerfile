# RCA Copilot.
#
# The image deliberately does NOT bundle a model backend. Which backend you use
# is a deployment decision:
#
#   claude_cli     mount your Claude Code credentials and binary (see below).
#                  This is the path that uses a Claude Pro/Max subscription.
#   anthropic      pass ANTHROPIC_API_KEY.
#   openai_compat  point llm.openai_compat.base_url at a model server; on Linux
#                  a host-local Ollama is reachable at host.docker.internal.

FROM python:3.12-slim AS base

# ripgrep makes code search roughly an order of magnitude faster than the pure
# Python fallback. git is needed only if you mount a repository to analyse.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ripgrep git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependency layer first, so source edits do not invalidate the install.
COPY pyproject.toml README.md ./
COPY rca ./rca
RUN pip install --no-cache-dir ".[rag,sheets,connectors,anthropic,server]"

# Configuration and reference data are mounted at runtime rather than baked in,
# so one image serves every project and no client's taxonomy ends up in a layer.
COPY rca/scaffold_files /app/defaults

# Runs as a non-root user; the state directory must be writable.
RUN useradd --create-home --uid 10001 rca \
    && mkdir -p /app/.rca /app/reports \
    && chown -R rca:rca /app
USER rca

VOLUME ["/app/config", "/app/code", "/app/reports", "/app/.rca"]
EXPOSE 8000

# `rca doctor` is the honest readiness check: it reports which backends and
# sources are actually reachable rather than just that the process started.
HEALTHCHECK --interval=60s --timeout=30s --start-period=10s --retries=3 \
    CMD rca doctor > /dev/null || exit 1

ENTRYPOINT ["rca"]
CMD ["--help"]

# Examples
# --------
# Build:
#   docker build -t rca-copilot .
#
# Analyse a run with an Anthropic API key:
#   docker run --rm \
#     -e ANTHROPIC_API_KEY \
#     -v "$PWD/config:/app/config:ro" \
#     -v "$PWD/code:/app/code:ro" \
#     -v "$PWD/reports:/app/reports" \
#     rca-copilot analyze /app/code/results.json --provider anthropic
#
# Analyse using a Claude Pro subscription (mount the CLI and its credentials):
#   docker run --rm \
#     -v "$HOME/.claude:/home/rca/.claude" \
#     -v "$(command -v claude):/usr/local/bin/claude:ro" \
#     -v "$PWD/config:/app/config:ro" \
#     -v "$PWD/code:/app/code:ro" \
#     -v "$PWD/reports:/app/reports" \
#     rca-copilot analyze /app/code/results.json
#
# Web console:
#   docker run --rm -p 8000:8000 \
#     -v "$PWD/config:/app/config:ro" -v "$PWD/code:/app/code:ro" \
#     rca-copilot serve --host 0.0.0.0
