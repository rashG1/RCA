# RCA Agent - Agent Kernel Integration

## Setup

```bash
cd /home/rashmika/Desktop/RCA
source venv/bin/activate

# Install agent kernel
pip install agentkernel[openai]

# Set OpenAI API key (for agent kernel)
export OPENAI_API_KEY="your-openai-key-here"
```

## Running the Agent

```bash
# Start the agent kernel server
python -m Agents.RCA_Agent

# Server runs at: http://localhost:8000
```

## API Usage

### Option 1: REST API

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{
    "message": "Analyze error: dealSplit validation not working in deal8.spec.js",
    "agent": "RCA_Agent"
  }'
```

### Option 2: Python Client

```python
import requests

response = requests.post(
    'http://localhost:8000/chat',
    json={
        'message': 'Test failing: Cannot read property testClassName of undefined in test-base.js',
        'agent': 'RCA_Agent'
    }
)

print(response.json())
```

## How It Works

1. **User sends error** → Agent Kernel receives message
2. **Agent Kernel calls RCA_Agent** → Agent decides to use code_analyzer tool
3. **code_analyzer calls OpenCode** → OpenCode analyzes codebase
4. **OpenCode returns analysis** → Tool parses results
5. **Agent formats response** → Structured RCA output
6. **User gets solution** → Root cause + fix

## Tool Details

### code_analyzer Tool

**Input:**
- `error_description`: Detailed error message
- `code_path`: Path to code (default: "./code")

**Output:**
```json
{
  "status": "success",
  "root_cause": "Constructor not initialized",
  "affected_files": "test-base.js, test-utils.js",
  "solution": "Uncomment constructor and initialize properties",
  "full_analysis": "..."
}
```

## Configuration

Edit `.env` in RCA root directory:

```bash
# OpenAI key for OpenCode
OPENAI_API_KEY=sk-...

# Model for OpenCode
OPENCODE_MODEL=gpt-4o-mini
```

## Troubleshooting

**Agent not starting?**
```bash
# Check if port is available
lsof -i :8000

# Kill existing process
kill -9 $(lsof -t -i:8000)
```

**Tool not working?**
```bash
# Test OpenCode directly
cd /home/rashmika/Desktop/RCA
python -m src.main --code ./code --error "test error"
```

**No analysis returned?**
- Check OpenAI API key is set in `.env`
- Ensure code path exists
- Check OpenCode is working: `opencode --version`
