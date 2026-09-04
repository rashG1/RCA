#!/bin/bash

# RCA Agent - Easy Run Script
# This script handles building and running the Docker container

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}=== RCA Agent Docker Runner ===${NC}\n"

# Check if .env exists
if [ ! -f .env ]; then
    echo -e "${YELLOW}Warning: .env file not found!${NC}"
    echo "Creating .env from .env.example..."
    cp .env.example .env
    echo -e "${RED}Please edit .env file with your API credentials before continuing!${NC}"
    echo "Run: nano .env"
    exit 1
fi

# Create required directories
mkdir -p code

# Check if code directory is empty
if [ -z "$(ls -A code)" ]; then
    echo -e "${YELLOW}Warning: 'code' directory is empty!${NC}"
    echo "Mount your codebase to analyze in the 'code/' directory"
    echo "Example: cp -r /path/to/your/project/* code/"
    echo ""
fi

# Parse command line arguments
MODE="interactive"
INPUT_FILE=""

while [[ $# -gt 0 ]]; do
    case $1 in
        --single)
            MODE="single"
            INPUT_FILE="$2"
            shift 2
            ;;
        --build)
            echo -e "${GREEN}Building Docker image...${NC}"
            docker build -t rca-agent .
            echo -e "${GREEN}Build complete!${NC}"
            exit 0
            ;;
        --help)
            echo "Usage: ./run.sh [OPTIONS]"
            echo ""
            echo "Options:"
            echo "  --build          Build the Docker image only"
            echo "  --single FILE    Run single file analysis mode"
            echo "  --help           Show this help message"
            echo ""
            echo "Default: Run in interactive mode"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            echo "Run './run.sh --help' for usage information"
            exit 1
            ;;
    esac
done

# Build the image
echo -e "${GREEN}Building Docker image...${NC}"
BUILD_ARGS=()
if [ -n "${OPENCODE_INSTALL_CMD:-}" ]; then
    BUILD_ARGS+=("--build-arg" "OPENCODE_INSTALL_CMD=${OPENCODE_INSTALL_CMD}")
fi

docker build "${BUILD_ARGS[@]}" -t rca-agent . || {
    echo -e "${RED}Docker build failed!${NC}"
    exit 1
}

# Load environment variables
source .env

# If opencode is installed locally, mount it into the container
OPENCODE_BIN=$(command -v opencode || true)
DOCKER_OPENCODE_MOUNT=()
if [ -n "$OPENCODE_BIN" ]; then
    DOCKER_OPENCODE_MOUNT=(-v "$OPENCODE_BIN":/usr/local/bin/opencode:ro)
fi

# Run container based on mode
if [ "$MODE" = "single" ]; then
    if [ -z "$INPUT_FILE" ]; then
        echo -e "${RED}Error: --single requires an error file path${NC}"
        echo "Example: ./run.sh --single /path/to/error.txt"
        exit 1
    fi
    
    if [ ! -f "$INPUT_FILE" ]; then
        echo -e "${RED}Error: File not found: $INPUT_FILE${NC}"
        exit 1
    fi
    
    echo -e "${GREEN}Running in single-file analysis mode...${NC}"
    echo "Analyzing: $INPUT_FILE"
    echo ""

    ERROR_TEXT=$(cat "$INPUT_FILE")
    
    docker run -it --rm \
        "${DOCKER_OPENCODE_MOUNT[@]}" \
        -e OPENCODE_API_KEY="${OPENCODE_API_KEY}" \
        -e OPENCODE_MODEL="${OPENCODE_MODEL:-gpt-5}" \
        -e OPENCODE_INIT_CMD="${OPENCODE_INIT_CMD:-opencode /init}" \
        -e OPENCODE_PROMPT_CMD="${OPENCODE_PROMPT_CMD:-opencode run}" \
        rca-agent --code /app/code --error "$ERROR_TEXT"
else
    echo -e "${GREEN}Running in interactive mode...${NC}"
    echo "Press Ctrl+C to stop"
    echo ""
    
    docker run -it --rm \
        "${DOCKER_OPENCODE_MOUNT[@]}" \
        -e OPENCODE_API_KEY="${OPENCODE_API_KEY}" \
        -e OPENCODE_MODEL="${OPENCODE_MODEL:-gpt-5}" \
        -e OPENCODE_INIT_CMD="${OPENCODE_INIT_CMD:-opencode /init}" \
        -e OPENCODE_PROMPT_CMD="${OPENCODE_PROMPT_CMD:-opencode run}" \
        rca-agent --code /app/code --interactive
fi
