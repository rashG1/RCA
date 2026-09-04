"""Project scaffolding for ``rca init``.

The canonical default configuration lives in :mod:`rca.scaffold_files` and is
copied into a project on init. Keeping one authoritative copy inside the package
means the defaults a new user gets are exactly the defaults the code was written
against — there is no second copy to drift.
"""

from __future__ import annotations

from pathlib import Path

SCAFFOLD_DIR = Path(__file__).parent / "scaffold_files"

#: source filename -> destination path, relative to the project root
LAYOUT: dict[str, str] = {
    "rca.yaml": "config/rca.yaml",
    "taxonomy.yaml": "config/taxonomy.yaml",
    "component_map.yaml": "config/component_map.yaml",
    "env.example": ".env.example",
}


def scaffold(target: Path, force: bool = False) -> tuple[list[Path], list[Path]]:
    """Write the starter files. Returns ``(written, skipped)``.

    Existing files are never overwritten without ``--force``: a config file is
    something a user has invested work in, and silently replacing it would be
    the worst possible behaviour for a command called "init".
    """
    written: list[Path] = []
    skipped: list[Path] = []

    for source_name, relative in LAYOUT.items():
        source = SCAFFOLD_DIR / source_name
        if not source.exists():
            continue
        destination = target / relative
        if destination.exists() and not force:
            skipped.append(destination)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        written.append(destination)

    return written, skipped
