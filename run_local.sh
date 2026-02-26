# #!/bin/bash
# # Local RCA Agent Test Script

# # Source the Python environment
# cd /home/rashmika/Desktop/RCA
# source venv/bin/activate

# # Export required environment variables
# export PYTHONPATH="/home/rashmika/Desktop/RCA:${PYTHONPATH}"
# export CODE_PATH="/home/rashmika/Desktop/RCA/code"

# # Load .env file and export OpenAI API key for OpenCode
# if [ -f .env ]; then
#     export $(grep -v '^#' .env | xargs)
# fi

# # Run the RCA agent in interactive mode
# python -m code_analyzer.main --code "${CODE_PATH}" --interactive
