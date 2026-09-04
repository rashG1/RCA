# RCA Agent - Complete Explanation for Humans

## 🎯 What is This Project?

This is a **Root Cause Analysis (RCA) Agent** - it's like a **detective for your code errors**. 

When your code breaks, instead of manually searching through hundreds of files to find the problem, you just describe the error and this tool finds it for you.

---

## 🧠 What is OpenCode?

OpenCode is a **coding AI assistant** that understands your entire codebase. It's like having a super-smart programmer who:
- Knows all your code files
- Can find where errors happen
- Explains what went wrong and why
- Suggests fixes

It works by:
1. **Indexing your code** (`opencode /init`) - scans all files and understands the structure
2. **Analyzing errors** (`opencode chat`) - reads your error description and finds the root cause

---

## 📁 What's in the `src/` Folder?

### File 1: `opencode_cli.py` (The Bridge)

**What it does:** Talks to OpenCode on your behalf

**Think of it like:** A telephone operator who calls OpenCode and passes messages back and forth

**Key functions:**
```
_run_command()     → Runs OpenCode commands
run_init()         → Calls "opencode /init" to scan your code
run_prompt()       → Sends your error to OpenCode and gets back the answer
```

**Example:**
```python
# When you say "analyze this error"
run_prompt(code_path, "opencode chat", "TypeError in main.js")
# It sends "TypeError in main.js" to OpenCode
# OpenCode analyzes it
# Returns the root cause
```

---

### File 2: `main.py` (The Controller)

**What it does:** The main program that you interact with

**Think of it like:** A restaurant waiter who takes your order and delivers it to the kitchen

**What happens:**

1. **Accepts your commands** (--code, --error, --interactive, etc.)
2. **Decides what to do** based on your input
3. **Calls OpenCode** using `opencode_cli.py`
4. **Shows you results**

---

## 🚀 How to Use It - Step by Step

### Setup (One Time)

```bash
# 1. Go to the project folder
cd /home/rashmika/Desktop/RCA

# 2. Create Python environment
python3 -m venv venv

# 3. Activate it
source venv/bin/activate

# 4. Update .env with your OpenAI API key
nano .env
# Change: OPENCODE_API_KEY=sk-your-key-here
```

### Run the Agent - 3 Ways

#### Way 1: Single Error (Fastest)
```bash
source venv/bin/activate
python -m src.main --code ./code --skip-init --error "TypeError: foo is undefined"
```
✅ Quick analysis, no waiting
❌ Doesn't understand full codebase context

#### Way 2: Interactive Mode (Best for Testing)
```bash
source venv/bin/activate
python -m src.main --code ./code --skip-init --interactive
```
Then at `>` prompt, type your error:
```
> TypeError: Cannot read property 'name' of undefined
[... OpenCode analyzes and shows root cause ...]

> Another error here
[... More analysis ...]

> exit
```
✅ Test multiple errors quickly
✅ No full codebase scan

#### Way 3: Full Analysis (Best Quality)
```bash
source venv/bin/activate
python -m src.main --code ./code --interactive
```
This will:
1. 🔍 Run `opencode /init` - scans ALL your code (~1-2 minutes first time)
2. ✅ Then opens interactive prompt
3. 📊 All analysis happens with FULL codebase understanding

---

## 🔄 How It Works - The Flow

```
You (User)
    ↓
main.py (parse arguments and decide what to do)
    ↓
opencode_cli.py (connects to OpenCode)
    ↓
OpenCode CLI (AI analyzes your code)
    ↓
Your terminal (shows the root cause analysis)
```

### Detailed Flow Example:

```
1. You run: python -m src.main --code ./code --error "TypeError on line 42"

2. main.py receives this and says:
   - Code path: ./code
   - Error: "TypeError on line 42"
   - Mode: single error (not interactive)

3. main.py calls opencode_cli.py:
   run_prompt(code_path="./code", 
              prompt_command="opencode chat",
              prompt="TypeError on line 42")

4. opencode_cli.py runs:
   subprocess.run(["opencode", "chat"], 
                  input="TypeError on line 42",
                  cwd="./code")

5. OpenCode CLI:
   - Reads your code
   - Sees "TypeError on line 42"
   - Searches for where this happens
   - Analyzes what went wrong
   - Returns explanation

6. Result appears in your terminal:
   "This error happens because..."
```

---

## 🛠️ Command Line Options Explained

| Option | What it does | Example |
|--------|------------|---------|
| `--code` | Where your code is | `--code ./code` |
| `--skip-init` | Skip scanning code (faster) | `--skip-init` |
| `--error` | Analyze ONE error | `--error "TypeError: foo"` |
| `--error-file` | Read error from file | `--error-file errors.txt` |
| `--interactive` | Type errors one by one | `--interactive` |
| `--init-cmd` | Custom init command | `--init-cmd "opencode /init"` |
| `--prompt-cmd` | Custom analysis command | `--prompt-cmd "opencode chat"` |

---

## 📊 Real Example

### Your Situation:
Your test is failing in `p8/p8-e2e/api/tests/imperium/base/test-base.js`

### What You Do:
```bash
source venv/bin/activate
python -m src.main --code ./code --interactive
```

### You See:
```
✅ RCA Agent ready. Paste error descriptions below. Type 'exit' to quit.

> 
```

### You Type:
```
> Test fails in p8/p8-e2e/api/tests/imperium/base/test-base.js. What's wrong?
```

### OpenCode Analyzes:
1. Finds that file
2. Checks what it imports from
3. Looks for function calls
4. Traces the error back to root cause
5. Shows you the answer

### You Get:
```
=== Root Cause Analysis ===

The test fails because the connection to the database is not initialized.
In test-base.js, line 15, it calls initDB() but this function is undefined.
Check if you imported it from ../database/init.js
The export is missing in that file.
```

---

## 🔌 How OpenCode Connects to Your Code

### Step 1: Indexing (`opencode /init`)
```
Scans entire /code folder
↓
Finds all .js, .py, .ts files
↓
Creates index of:
  - File structure
  - Function definitions
  - Imports/exports
  - Dependencies
↓
Stores in cache (fast on next run)
```

### Step 2: Analysis (`opencode chat`)
```
You give error: "TypeError: foo is undefined"
↓
OpenCode searches:
  - What is "foo"?
  - Where is it defined?
  - Where is it used incorrectly?
  - What files are involved?
↓
Uses AI to understand:
  - Why this error happens
  - What the root cause is
  - How to fix it
↓
Gives you explanation
```

---

## ⚙️ How the Code Works (Technical Details)

### `opencode_cli.py` - The Communication Layer

```python
def _run_command(command, cwd, stdin_text=None):
    """
    Runs a shell command and returns output
    
    Think of it like: typing a command in terminal
    """
    # command = "opencode chat"
    # cwd = "./code" (where to run it)
    # stdin_text = "your error message"
    
    result = subprocess.run(
        args,
        input=stdin_text,      # Send error message to OpenCode
        text=True,
        cwd=str(cwd),          # Run in code directory
        capture_output=True,   # Collect the response
        env=env                # Pass environment variables (API key)
    )
    
    return result.stdout.strip()  # Return OpenCode's response
```

### `main.py` - The Logic Layer

```python
if args.interactive:
    # Interactive mode
    while True:
        error = input("> ")  # Get error from user
        response = run_prompt(...)  # Send to OpenCode
        print(response)  # Show result
        
elif args.error:
    # Single error mode
    response = run_prompt(...)  # Analyze one error
    print(response)
    
elif not args.skip_init:
    # Full analysis mode
    run_init(...)  # Scan codebase first
    # Then accept errors
```

---

## 🔑 Configuration (`.env` File)

```dotenv
OPENCODE_API_KEY=sk-...      # Your OpenAI API key (for authentication)
OPENCODE_MODEL=gpt-4o        # Which AI model to use
OPENCODE_INIT_CMD=opencode /init    # Command to scan code
OPENCODE_PROMPT_CMD=opencode chat   # Command to analyze errors
```

---

## 📈 When to Use Each Mode

| Situation | Mode | Command |
|-----------|------|---------|
| Testing quickly | Single error | `--error "..."` |
| Multiple errors | Interactive | `--interactive` |
| Need full context | Full analysis | (remove `--skip-init`) |
| Import file | From file | `--error-file errors.txt` |

---

## 🎓 Summary

**This tool is a chain:**

1. **You** write `python -m src.main --error "my error"`
2. **main.py** receives it and understands what you want
3. **opencode_cli.py** calls the OpenCode CLI tool
4. **OpenCode** analyzes your code and AI finds the root cause
5. **Result** appears in your terminal

**It's basically automating this:**
```
❌ Manual way: Search files manually for the bug
✅ Our way: Describe error → Tool finds it automatically
```

**Think of it as:**
- 🤖 Smart assistant for code errors
- 📖 Reads your entire codebase
- 🔍 Finds the root cause
- 💡 Explains what went wrong

---

## 🚀 Next Steps

1. **Make sure you have an OpenAI API key** in `.env`
2. **Run:** `python -m src.main --code ./code --interactive`
3. **Type your error** at the `>` prompt
4. **Get the root cause analysis!**

That's it! 🎉
