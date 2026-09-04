# Local Testing Setup for RCA Agent

## Quick Start (No Docker)

### 1. Create Virtual Environment (One-time setup)
```bash
cd /home/rashmika/Desktop/RCA
python3 -m venv venv
source venv/bin/activate
```

### 2. Verify OpenCode CLI
```bash
opencode --version
# Should output: 1.2.10 (or similar)
```

### 3. Run the Agent Locally

#### Option A: Interactive Mode (recommended for testing)
```bash
source venv/bin/activate
python -m src.main --code /home/rashmika/Desktop/RCA/code --skip-init --interactive
```

Or use the provided script:
```bash
./run_local.sh
```

#### Option B: Single Error Analysis
```bash
source venv/bin/activate
python -m src.main --code /home/rashmika/Desktop/RCA/code --skip-init --error "Your error message here"
```

#### Option C: Error from File
```bash
source venv/bin/activate
python -m src.main --code /home/rashmika/Desktop/RCA/code --skip-init --error-file /path/to/error.txt
```

#### Option D: With OpenCode /init (Full Analysis)
```bash
source venv/bin/activate
python -m src.main --code /home/rashmika/Desktop/RCA/code --interactive
```
This will run OpenCode /init first to index the codebase before accepting error prompts.

## Command-line Options

```
--code PATH              Path to codebase (default: /app/code)
--init-cmd CMD          OpenCode init command (default: opencode /init)
--prompt-cmd CMD        OpenCode prompt command (default: opencode chat)
--skip-init             Skip running OpenCode /init
--error TEXT            Analyze a single error and exit
--error-file PATH       Path to error text file
--interactive           Run interactive prompt mode
```

## Using run_local.sh

The `run_local.sh` script automates the setup:
```bash
chmod +x run_local.sh
./run_local.sh
```

This:
1. Activates the Python virtual environment
2. Sets PYTHONPATH correctly
3. Runs the agent in interactive mode
4. Points to your code directory

## Environment Variables

You can override defaults via environment variables:
```bash
export CODE_PATH="/path/to/your/code"
export OPENCODE_INIT_CMD="opencode /init"
export OPENCODE_PROMPT_CMD="opencode chat"
python -m src.main --code "$CODE_PATH" --interactive
```

## Workflow

1. **Start the agent:**
   ```bash
   ./run_local.sh
   ```

2. **Paste or type your error message at the `>` prompt**

3. **Review the root cause analysis from OpenCode**

4. **Type `exit` or `quit` to stop**

## Testing with Example Code

The code is located in `/home/rashmika/Desktop/RCA/code/p8`. You can:
- Test with actual errors from your project
- Copy your own codebase to the `code/` directory
- Modify files and test how the agent responds

## Troubleshooting

### "opencode: command not found"
Install OpenCode CLI:
```bash
npm install -g opencode
```

### "Python module not found"
Ensure you're in the virtual environment:
```bash
source venv/bin/activate
```

### Invalid API Key
Update `.env` with your actual OpenCode API key:
```bash
nano .env
# Edit OPENCODE_API_KEY value
```

## Performance Notes

- **Local testing** is much faster than Docker
- First run may take longer as OpenCode indexes the codebase
- Subsequent runs are faster
- Use `--skip-init` for quick testing (skip codebase indexing)

## Next Steps

When ready to deploy:
- Use Docker: `./run.sh` (builds and runs in container)
- Deploy to EC2: Modify Dockerfile for production setup
