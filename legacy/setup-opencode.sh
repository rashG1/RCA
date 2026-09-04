#!/bin/bash
# Configure OpenCode for container runtime
mkdir -p /root/.config/opencode

# If no API key is provided, remove any existing config to allow free/default provider
if [ -z "${OPENCODE_API_KEY}" ]; then
  rm -f /root/.config/opencode/opencode.json
  echo " No OPENCODE_API_KEY set. Using default OpenCode provider (e.g., big-pickle)."
  exit 0
fi

# If an API key is provided, do not write a config file with unsupported schema.
# Rely on OpenCode's native credential handling or environment variables.
rm -f /root/.config/opencode/opencode.json
echo "OPENCODE_API_KEY is set. Skipping opencode.json generation to avoid invalid schema."
