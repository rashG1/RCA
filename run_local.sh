#!/bin/bash
# Local RCA Agent Test Script

# Source the Python environment
cd /home/rashmika/Desktop/RCA
source venv/bin/activate

# Export required environment variables
export PYTHONPATH="/home/rashmika/Desktop/RCA:${PYTHONPATH}"
export CODE_PATH="/home/rashmika/Desktop/RCA/code"

# Run the RCA agent in interactive mode
python -m src.main --code "${CODE_PATH}" --interactive
