# RCA Agent - Root Cause Analysis

AI-powered agent for analyzing code errors and finding root causes using OpenCode.

## Quick Start

```bash
# 1. Activate environment
cd /home/rashmika/Desktop/RCA
source venv/bin/activate

# 2. Run RCA Agent (CLI mode)
python -m agents.rca_agent

# Or use the launcher script
./run_rca.sh
```

## Usage

### CLI Mode (Interactive)
```bash
python -m agents.rca_agent

# Then describe your error:
> test S3.5 fails in deal8.spec.js with invalid data types
> NullPointerException in line 42 of deal8.spec.js
```

### Server Mode (REST API)
```bash
python -m agents.rca_agent server
# API available at http://localhost:8000
```

## How It Works

1. **You describe an error** with file path and details
2. **RCA Agent uses OpenCode** to search your indexed codebase
3. **OpenCode finds relevant files** and reads the code
4. **AI analyzes** the code context and error
5. **Returns root cause + solution**

## Setup

### First Time Setup
```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure .env file
OPENAI_API_KEY=your_key_here
OPENCODE_MODEL=gpt-4o

# 3. Index your codebase (one time)
cd code/p8-e2e
opencode /init
```

### Configuration

Edit `.env` file:
```bash
OPENAI_API_KEY=sk-...        # Your OpenAI API key (for Agent Kernel)
OPENCODE_MODEL=gpt-4o        # Model name (unused by OpenCode CLI)
```

**Note:** OpenCode currently uses its free "big-pickle" model, not your OpenAI key.

## Architecture

```
User Input
    ↓
agents/rca_agent.py (Main Entry Point)
    ↓
Agent Kernel (OpenAI)
    ↓
agents/tools.py (code_analyzer)
    ↓
src/main.py (OpenCode wrapper)
    ↓
OpenCode CLI (with indexed codebase)
    ↓
AI Model (big-pickle)
    ↓
Analysis Result
```

## Files

- **`agents/rca_agent.py`** - Main entry point (run this)
- **`agents/tools.py`** - code_analyzer tool
- **`src/main.py`** - OpenCode CLI wrapper
- **`rca_cli_simple.py`** - Old file (deprecated, don't use)
- **`run_rca.sh`** - Quick launcher script

## Tips

- **Be specific**: Include file paths in your error description
- **Wait patiently**: Analysis takes 2-5 minutes
- **Re-index after changes**: Run `opencode /init` if you edit files

## Troubleshooting

### "Taking too long"
- Normal! OpenCode needs 2-5 minutes to analyze
- Don't press Ctrl+C, let it finish

### "Stale results"
- Re-run `opencode /init` in your code directory
- OpenCode uses a snapshot, not live files

### "Import errors"
```bash
# Make sure you're in the right directory
cd /home/rashmika/Desktop/RCA
source venv/bin/activate
```

## Documentation

- [EXPLANATION.md](EXPLANATION.md) - Detailed explanation for humans
- [QUICK_START.md](QUICK_START.md) - Quick setup guide
- [HOW_TO_USE.md](HOW_TO_USE.md) - Usage examples
