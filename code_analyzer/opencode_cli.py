"""
OpenCode CLI wrapper.

Runs /init and submits prompts via the OpenCode CLI.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path
from typing import Optional


class OpenCodeCLIError(RuntimeError):
    pass


def _run_command(command: str, cwd: Path, stdin_text: Optional[str] = None) -> str:
    args = shlex.split(command)
    env = os.environ.copy()
    
    # Use Popen for better handling of interactive commands
    process = subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # Merge stderr into stdout
        text=True,
        cwd=str(cwd),
        env=env,
    )
    
    # Send input and wait for completion
    stdout, _ = process.communicate(input=stdin_text, timeout=600)  # 10 min timeout
    
    if process.returncode != 0:
        raise OpenCodeCLIError(
            f"Command failed: {command}\nOutput:\n{stdout}"
        )
    
    return stdout.strip()


def run_init(code_path: Path, init_command: str) -> str:
    """Run OpenCode /init in the codebase directory."""
    return _run_command(init_command, cwd=code_path)


def run_prompt(code_path: Path, prompt_command: str, prompt: str) -> str:
    """Send a prompt to OpenCode via CLI and return its response."""
    return _run_command(prompt_command, cwd=code_path, stdin_text=prompt)