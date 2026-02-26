# #!/bin/bash

# # RCA Agent - Quick Setup Script

# echo "🚀 Setting up RCA Agent..."
# echo ""

# # Create directories
# echo "Creating directories..."
# mkdir -p code

# # Copy .env if doesn't exist
# if [ ! -f .env ]; then
#     echo " Creating .env file..."
#     cp .env.example .env
#     echo ""
#     echo " IMPORTANT: Edit .env file with your API credentials!"
#     echo "Run: nano .env"
#     echo ""
# else
#     echo ".env file already exists"
# fi

# # Make run script executable
# chmod +x run.sh

# echo ""
# echo " Setup complete!"
# echo ""
# echo "Next steps:"
# echo "  1. Edit .env with your API credentials: nano .env"
# echo "  2. Copy your code to analyze: cp -r /path/to/project/* code/"
# echo "  3. Run the agent: ./run.sh"
# echo ""
# echo "For help: ./run.sh --help"
