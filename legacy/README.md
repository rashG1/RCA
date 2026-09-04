# Legacy — the original OpenCode prototype

Everything in this directory is the **first version** of this project: a thin
wrapper that shelled out to the OpenCode CLI and passed it an error string.

It has been superseded by RCA Copilot (`rca/`), and is kept here only so the
original approach stays readable in the history. Nothing in the current system
imports from it, and none of these instructions still apply.

## What it did

`src/main.py` parsed CLI arguments and handed an error message to
`src/opencode_cli.py`, which ran `opencode run` as a subprocess in the codebase
directory and printed whatever came back.

## Why it was replaced

The prototype worked, but it had no way to get better, because every hard part
of root cause analysis was delegated wholesale to a single opaque prompt:

- **No deduplication.** 240 failing tests meant 240 separate analyses of what
  were usually five or six underlying problems.
- **No routing.** Every failure got the same treatment. A network timeout and an
  assertion mismatch need completely different evidence, and neither got it.
- **One source.** It could read the codebase and nothing else — not the product
  specification that says what the behaviour should have been, not the server
  logs that hold the actual exception, not the API contract that says whether a
  500 was even legal.
- **No citations.** Output was prose with no way to check any claim against
  something a human could open.
- **No cost control.** Nothing bounded how much a run could spend.
- **Tied to OpenAI via OpenCode.** The config asked for an OpenAI key, which is
  the wrong shape for someone whose model access is a Claude subscription.

The current system addresses each of those directly. See the top-level
[README.md](../README.md) and [ARCHITECTURE.md](../ARCHITECTURE.md).

## Safe to delete

Nothing depends on this directory. `git rm -r legacy/` whenever you want it gone.
