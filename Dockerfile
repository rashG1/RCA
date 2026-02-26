FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install Node.js for OpenCode CLI
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y nodejs \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Optional: install OpenCode CLI (provide via build-arg) - now redundant since already installed above
ARG OPENCODE_INSTALL_CMD=""
RUN if [ -n "$OPENCODE_INSTALL_CMD" ]; then sh -c "$OPENCODE_INSTALL_CMD"; fi

# Copy application code
COPY src ./src

# Copy codebase into image (place your code in ./code before build)
COPY code /app/code

# Create OpenCode config directory
RUN mkdir -p /root/.config/opencode

# Copy setup script and opencode template
COPY setup-opencode.sh /app/setup-opencode.sh
RUN chmod +x /app/setup-opencode.sh


# Create index/cache directory
RUN mkdir -p /app/.rca

# Set environment variables (can be overridden at runtime)
ENV PYTHONUNBUFFERED=1

# Setup OpenCode before running main app
ENTRYPOINT ["/bin/bash", "-c", "/app/setup-opencode.sh && python -m code_analyzer.main"]

# Default arguments (interactive mode)
CMD ["--code", "/app/code", "--interactive"]
