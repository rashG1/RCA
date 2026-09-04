"""Format detection and dispatch.

Detection is by content, not extension, because ``results.json`` could be a
Playwright report or a homegrown export, and guessing wrong produces a confusing
error three layers down.
"""

from __future__ import annotations

from pathlib import Path

from ..core.errors import IngestError
from .base import FailureLoader, LoadedFailures
from .junit_xml import JUnitXMLLoader
from .playwright_json import PlaywrightJSONLoader
from .sheet import SheetLoader

#: Order matters — the first loader that claims the file wins, so the specific
#: content-sniffing loaders must be tried before the generic sheet loader.
LOADER_CLASSES: list[type[FailureLoader]] = [
    PlaywrightJSONLoader,
    JUnitXMLLoader,
    SheetLoader,
]


def supported_formats() -> dict[str, str]:
    return {
        "playwright-json": "Playwright JSON reporter (--reporter=json)",
        "junit-xml": "JUnit XML from any CI system",
        "sheet": "Error sheet: .csv, .tsv, .xlsx, .xlsm, .ods",
    }


def detect_loader(
    path: Path,
    extra_aliases: dict[str, list[str]] | None = None,
) -> FailureLoader:
    for loader_class in LOADER_CLASSES:
        loader = loader_class(extra_aliases)
        if loader.can_load(path):
            return loader
    raise IngestError(
        f"No loader recognised {path.name} ({path.suffix or 'no extension'}).",
        hint="Supported: " + ", ".join(supported_formats()),
    )


def load_failures(
    path: str | Path,
    extra_aliases: dict[str, list[str]] | None = None,
) -> LoadedFailures:
    """Load one file, or merge every recognised file in a directory."""
    target = Path(path).expanduser()
    if not target.exists():
        raise IngestError(f"Input not found: {target}")

    if target.is_file():
        return detect_loader(target, extra_aliases).load(target)

    merged = LoadedFailures(source_path=target, format_name="mixed")
    candidates = sorted(p for p in target.rglob("*") if p.is_file())
    for candidate in candidates:
        try:
            loader = detect_loader(candidate, extra_aliases)
        except IngestError:
            continue
        try:
            loaded = loader.load(candidate)
        except IngestError as exc:
            merged.warnings.append(f"{candidate.name}: {exc.message}")
            continue
        merged.records.extend(loaded.records)
        merged.warnings.extend(f"{candidate.name}: {w}" for w in loaded.warnings)

    if not merged.records:
        raise IngestError(
            f"No failures found in {target}.",
            hint="Supported: " + ", ".join(supported_formats()),
        )
    return merged
