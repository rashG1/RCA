"""
RCA Agent - OpenCode CLI Mode

- Runs OpenCode /init before analysis
- Accepts error descriptions as input
- Sends prompt directly to OpenCode CLI
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Load environment variables from .env file
from dotenv import load_dotenv
load_dotenv()

from .opencode_cli import run_init, run_prompt, OpenCodeCLIError


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RCA Agent - OpenCode CLI Mode")
    parser.add_argument("--code", default=os.getenv("CODE_PATH", "/app/code"), help="Path to codebase")
    parser.add_argument(
        "--init-cmd",
        default=os.getenv("OPENCODE_INIT_CMD", "opencode /init"),
        help="OpenCode init command (run in code directory)",
    )
    parser.add_argument(
        "--prompt-cmd",
        default=os.getenv("OPENCODE_PROMPT_CMD", "opencode run"),
        help="OpenCode prompt command (reads prompt from stdin)",
    )
    parser.add_argument("--skip-init", action="store_true", help="Skip OpenCode /init")
    parser.add_argument("--error", default=None, help="Analyze a single error and exit")
    parser.add_argument("--error-file", default=None, help="Path to error text file")
    parser.add_argument("--interactive", action="store_true", help="Run interactive prompt")
    return parser.parse_args()


def load_error_from_file(path: str) -> str:
    return Path(path).read_text(errors="ignore")


def main() -> int:
    args = parse_args()

    code_path = Path(args.code).resolve()
    if not code_path.exists():
        print(f"Code path not found: {code_path}", file=sys.stderr)
        return 1
    if not args.skip_init:
        try:
            print("Running OpenCode /init...")
            run_init(code_path, args.init_cmd)
            print("OpenCode /init completed.")
        except OpenCodeCLIError as exc:
            print(str(exc), file=sys.stderr)
            return 1

    if args.error_file:
        error_text = load_error_from_file(args.error_file)
        try:
            response = run_prompt(code_path, args.prompt_cmd, error_text)
            print(response)
        except OpenCodeCLIError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0

    if args.error:
        try:
            response = run_prompt(code_path, args.prompt_cmd, args.error)
            print(response)
        except OpenCodeCLIError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0

    if args.interactive or (not args.error and not args.error_file):
        print("RCA Agent ready. Paste error descriptions below. Type 'exit' to quit.")
        while True:
            try:
                error_text = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nExiting.")
                break

            if error_text.lower() in {"exit", "quit"}:
                break

            if not error_text:
                continue

            try:
                response = run_prompt(code_path, args.prompt_cmd, error_text)
                print("\n=== Root Cause Analysis ===")
                print(response)
            except OpenCodeCLIError as exc:
                print(str(exc), file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
