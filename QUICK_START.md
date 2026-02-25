# 🚀 Quick Start - RCA Agent Local Testing

## 30-Second Setup

```bash
cd /home/rashmika/Desktop/RCA

# 1. Create Python environment (one time)
python3 -m venv venv
source venv/bin/activate

# 2. Run the agent
python -m src.main --code ./code --skip-init --interactive
```

## What to Expect

```
✅ RCA Agent ready. Paste error descriptions below. Type 'exit' to quit.

> NullPointerException on line 42
[... OpenCode analyzes your code and returns root cause ...]

> TypeError: foo is undefined
[... Analysis ...]

> exit
```

## Or Use the Script

```bash
./run_local.sh
```

## Alternative: One-liner Test

```bash
source venv/bin/activate && python -m src.main --code ./code --skip-init --error "Your error message"
```

## Command Options

```bash
# Interactive mode (recommended)
python -m src.main --code ./code --skip-init --interactive

# Single error analysis
python -m src.main --code ./code --skip-init --error "error message"

# From error file
python -m src.main --code ./code --skip-init --error-file errors.txt

# Full analysis with codebase indexing
python -m src.main --code ./code --interactive
```

## Next Steps

- See [LOCAL_SETUP.md](LOCAL_SETUP.md) for all options
- Ready for Docker? Use `./run.sh` (requires .env with API key)
- Questions? Check README.md

---

**No Docker needed for development!** Start testing immediately locally.
