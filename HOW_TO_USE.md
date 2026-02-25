# How to Use RCA Agent - Step by Step Guide

## What This Does

The `parse_args()` function sets up **command-line options** for the RCA Agent. It defines what arguments you can pass when running the program.

## The Arguments Explained

```python
--code PATH              # Where your code is located
--init-cmd COMMAND       # Command to scan/index your code
--prompt-cmd COMMAND     # Command to analyze errors
--skip-init              # Skip code scanning (faster)
--error MESSAGE          # Analyze a single error
--error-file PATH        # Read error from a file
--interactive            # Type errors one at a time (interactive mode)
```

---

## How to Use - 4 Ways

### Way 1: Interactive Mode (Recommended for Testing)

```bash
cd /home/rashmika/Desktop/RCA
source venv/bin/activate

# Start the agent in interactive mode
python -m src.main --code ./code --interactive
```

**What happens:**
```
RCA Agent ready. Paste error descriptions below. Type 'exit' to quit.

> 
```

At the `>` prompt, type your error:
```
> E2E test fails because admin.setSystemState("MAINTENANCE") doesn't wait for confirmation
```

OpenCode analyzes it and shows:
```
=== Root Cause Analysis ===

[OpenCode analyzes your code and shows the root cause]
```

**Then type another error or 'exit' to quit.**

---

### Way 2: Single Error (Fastest)

```bash
python -m src.main --code ./code --skip-init --error "Your error message here"
```

**Example:**
```bash
python -m src.main --code ./code --skip-init --error "TypeError: Cannot read property 'name' of undefined"
```

**Output:**
```
=== Root Cause Analysis ===
[Analysis result]
```

---

### Way 3: Error from File

Create a file with your error message:

```bash
echo "Your error description" > error.txt
```

Then run:
```bash
python -m src.main --code ./code --skip-init --error-file error.txt
```

---

### Way 4: Full Analysis (Scan Code First)

For deeper analysis, let OpenCode scan your entire codebase first:

```bash
python -m src.main --code ./code --interactive
```

This will:
1. 🔍 Run `opencode /init` (scans all your code - takes 1-2 minutes first time)
2. ✅ Then prompt for errors
3. 📊 Analyze with FULL codebase understanding (much better answers!)

---

## Real Example - Deal1.spec.js

Your file: `p8/p8-e2e/api/tests/imperium/trading/deal-split/deal1.spec.js`

### Run this:

```bash
cd /home/rashmika/Desktop/RCA
source venv/bin/activate
python -m src.main --code ./code --interactive
```

### Then paste at `>` prompt:

```
Syntax error in deal1.spec.js line 46 - missing comma after trader1 object definition in traderSessions. What files import this test and what will break?
```

### OpenCode will:
1. ✅ Find the syntax error on line 46
2. ✅ Show which tests import this file
3. ✅ Explain what will break
4. ✅ Suggest the fix

---

## Understanding the Code Flow

```
You run: python -m src.main --code ./code --error "my error"
                                              ↓
                            parse_args() processes this
                                              ↓
                        Creates arguments:
                        - code: "./code"
                        - error: "my error"
                        - prompt_cmd: "opencode run"
                                              ↓
                            main() receives arguments
                                              ↓
                        Calls: run_prompt(code_path, "opencode run", "my error")
                                              ↓
                        Sends "my error" to OpenCode CLI
                                              ↓
                        OpenCode analyzes your code
                                              ↓
                        Returns root cause analysis
                                              ↓
                        Prints result to terminal
```

---

## Quick Command Reference

```bash
# Interactive mode (best for exploration)
python -m src.main --code ./code --interactive

# Single error, no init (fastest)
python -m src.main --code ./code --skip-init --error "error message"

# With custom prompt command
python -m src.main --code ./code --skip-init --prompt-cmd "opencode run" --error "error message"

# Full analysis with init
python -m src.main --code ./code --interactive

# From error file
python -m src.main --code ./code --error-file errors.txt

# Skip initialization for faster testing
python -m src.main --code ./code --skip-init --interactive

# Override BOTH init and prompt commands
python -m src.main --code ./code --init-cmd "opencode /init" --prompt-cmd "opencode run" --interactive

# Specify all options explicitly
python -m src.main \
  --code ./code \
  --init-cmd "opencode /init" \
  --prompt-cmd "opencode run" \
  --interactive
```

---

## Understanding --prompt-cmd

The `--prompt-cmd` flag **overrides the default command** used to analyze errors.

### How it works:

```
Default (from .env):  opencode run
Your override:        opencode run
                      opencode chat
                      opencode anything-else
```

### Examples:

```bash
# Use default from .env (OPENCODE_PROMPT_CMD=opencode run)
python -m src.main --code ./code --error "test error"

# Explicitly use opencode run
python -m src.main --code ./code --prompt-cmd "opencode run" --error "test error"

# Use different command if needed
python -m src.main --code ./code --prompt-cmd "opencode chat" --error "test error"

# Interactive with custom prompt command
python -m src.main --code ./code --prompt-cmd "opencode run" --interactive
```

---

## Quick Command Reference

---

## What parse_args() Does (Technical)

```python
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(...)  # Create parser
    parser.add_argument("--code", ...)     # Add --code option
    parser.add_argument("--init-cmd", ...) # Add --init-cmd option
    # ... more arguments ...
    return parser.parse_args()  # Parse and return the arguments
```

**When you run:**
```bash
python -m src.main --code ./code --error "test"
```

**parse_args() converts this to:**
```python
{
    'code': './code',
    'error': 'test',
    'init_cmd': 'opencode /init',
    'prompt_cmd': 'opencode run',
    'skip_init': False,
    'error_file': None,
    'interactive': False
}
```

Then `main()` receives this and decides what to do!

---

## Best Practices

✅ **DO:**
- Use `--interactive` for exploration
- Use `--skip-init --error` for quick tests
- Be specific in error descriptions
- Include file paths in your error message

❌ **DON'T:**
- Ask vague questions without file paths
- Expect answers without running `/init` first
- Use the free model for complex analysis (use OpenAI key instead)

---

## Summary

The `parse_args()` function is just the **setup**. The real magic happens when you:

1. **Run the command** with your error
2. **OpenCode scans** your codebase
3. **OpenCode analyzes** your error
4. **Gets root cause** and shows you the fix

**Try this NOW:**

```bash
cd /home/rashmika/Desktop/RCA
source venv/bin/activate
python -m src.main --code ./code --skip-init --error "What's wrong with line 46 in deal1.spec.js?"
```

Then you'll see the actual analysis! 🚀
