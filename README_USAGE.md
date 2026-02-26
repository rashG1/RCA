# RCA Agent - Usage Guide

## Setup Complete ✅

Your RCA Agent is now fully configured and working with:
- OpenCode CLI for deep code analysis
- Agent Kernel for structured agent interface
- OpenAI gpt-4o-mini for AI-powered analysis

## How to Use

### Option 1: Agent Kernel CLI (Recommended)

```bash
cd /home/rashmika/Desktop/RCA
source venv/bin/activate
python rca_cli_simple.py
```

Then enter your error description:
```
S1.1 P&I calculation fails in deal8.spec.js
```

**Important**: Wait 2-3 minutes for analysis. DO NOT interrupt (Ctrl+C).

### Option 2: Direct OpenCode (Faster for Testing)

```bash
cd /home/rashmika/Desktop/RCA
source venv/bin/activate
echo "your error description here" | python -m src.main --code ./code/p8-e2e --interactive
```

## What Happens

1. **`/init` runs automatically** - OpenCode indexes your codebase (first time only)
2. **Analysis runs** - OpenAI analyzes the code and error
3. **Result displays** - Exact OpenCode output with reason and solution

## Expected Output Format

The agent will return the exact OpenCode analysis, which includes:
- Root cause explanation
- Affected files
- Detailed solution steps
- Code context

## Troubleshooting

### Timeout Error
- OpenCode needs time to analyze large codebases
- Wait at least 3 minutes before cancelling
- First run takes longer due to `/init`

### Environment Variable Missing
- Check `.env` file has `OPENAI_API_KEY`
- Check `.env` file has `OPENCODE_MODEL=gpt-4o-mini`

### Wrong Output
- The agent now passes through exact OpenCode output
- No reformatting or modification happens

## Architecture

```
User Input
  ↓
Agent Kernel (rca_cli_simple.py)
  ↓
RCA_Agent (Agents/RCA_Agent.py)
  ↓
code_analyzer tool (Agents/tools.py)
  ↓
src/main.py (--error mode)
  ↓
OpenCode CLI (opencode binary)
  ↓
OpenAI API (gpt-4o-mini)
  ↓
Analysis Result (passed through unchanged)
```

## Tips

- Be specific in error descriptions
- Include file paths if known
- Mention test case names
- First analysis is slower (indexing)
- Subsequent analyses are faster (cache)
