# UV Package Manager - Quick Reference

## ✅ Why .venv Still Exists

**uv automatically creates and manages `.venv/`** - this is normal and expected!

- ✅ **uv creates .venv** - It's uv's virtual environment (not manual)
- ✅ **No activation needed** - `uv run` handles it automatically
- ✅ **Ignore it in git** - Already in `.gitignore`

## 📦 What Changed

### Before (Old Way)
```
venv/                     ← Manual virtual environment
requirements.txt          ← Manual dependency list
pip install -r requirements.txt
source venv/bin/activate
python script.py
```

### After (With UV)
```
.venv/                    ← UV-managed (automatic)
pyproject.toml            ← Modern config
uv.lock                   ← Locked versions (like package-lock.json)
uv run python script.py   ← No activation needed!
```

## 🚀 Common Commands

```bash
# Run scripts (no activation needed)
uv run python script.py
./run.sh

# Add new package
uv add package-name

# Remove package
uv remove package-name

# Sync dependencies (reinstall from lock file)
uv sync

# Update all packages
uv lock --upgrade
```

## 📁 What to Commit to Git

✅ **Commit these:**
- `pyproject.toml` - Project config
- `uv.lock` - Locked dependency versions (reproducibility)
- `.gitignore` - Git ignore rules

❌ **Don't commit:**
- `.venv/` - UV's virtual environment (ignored)
- `.env` - API keys and secrets (ignored)
- `__pycache__/` - Python cache (ignored)

## 🔄 For New Team Members

```bash
# 1. Install uv
curl -Ls https://astral.sh/uv/install.sh | sh

# 2. Clone repo
git clone <repo>
cd RCA

# 3. Install dependencies (automatic)
uv sync

# 4. Run
./run.sh
```

**That's it!** No manual venv creation, no pip install!

## 🧹 Removed Files

These are no longer needed:
- ✅ `requirements.txt` - Replaced by `pyproject.toml`
- ✅ `venv/` - Replaced by `.venv/` (UV-managed)

## 💡 Key Benefits

1. **No activation** - `uv run` handles everything
2. **Faster** - Written in Rust, 10-100x faster than pip
3. **Reproducible** - `uv.lock` ensures exact versions
4. **Modern** - Uses `pyproject.toml` standard
5. **Simple** - One tool for everything
