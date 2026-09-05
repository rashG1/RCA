"""Packaging guards.

These exist because of a bug that shipped: `pyproject.toml` declared a
`force-include` table for data directories that hatchling already includes via
`packages = ["rca"]`. Every file was added to the wheel twice and the build
failed with "A second file is being added to the wheel archive".

An **editable** install never builds a wheel, so the whole test suite passed
while `pip install .` and the Docker image were both broken. These tests check
the two things that would have caught it, in under a millisecond.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "rca"

#: Non-Python files the package loads at runtime. Each is looked up relative to
#: its module, so a wheel missing any of them fails at first use, not at import.
DATA_FILES = [
    "scaffold_files/rca.yaml",
    "scaffold_files/taxonomy.yaml",
    "scaffold_files/component_map.yaml",
    "scaffold_files/env.example",
    "report/templates/report.md.j2",
    "report/templates/report.html.j2",
    "interfaces/web/console.html",
]


@pytest.fixture(scope="module")
def pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("relative", DATA_FILES)
def test_runtime_data_file_exists(relative):
    assert (PACKAGE / relative).is_file(), f"rca/{relative} is missing"


def test_force_include_does_not_duplicate_package_files(pyproject):
    """The exact bug: forcing in a path already covered by `packages`.

    Hatchling ships everything under a declared package directory. Naming any of
    it again in force-include adds it twice and breaks the wheel build.
    """
    wheel = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]
    packages = [p.strip("/") for p in wheel.get("packages", [])]

    for source in wheel.get("force-include", {}):
        source = source.strip("./").strip("/")
        for package in packages:
            assert not source.startswith(package), (
                f"force-include '{source}' sits inside package '{package}', which "
                f"hatchling already includes — the wheel build will fail with "
                f"'A second file is being added to the wheel archive'."
            )


def test_declared_packages_exist(pyproject):
    for package in pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]:
        assert (ROOT / package).is_dir(), f"declared package '{package}' does not exist"


def test_readme_referenced_by_metadata_exists(pyproject):
    # A missing readme fails the build with an error that names neither the
    # readme nor the package, which is a genuinely confusing way to lose an hour.
    assert (ROOT / pyproject["project"]["readme"]).is_file()


def test_every_extra_is_reachable_from_all(pyproject):
    """`[all]` must actually mean all, or a documented install is incomplete."""
    extras = pyproject["project"]["optional-dependencies"]
    combined = {
        requirement.split(">")[0].split("[")[0].split("=")[0].strip()
        for requirement in extras["all"]
    }

    for name, requirements in extras.items():
        if name in {"all", "dev"}:
            continue
        for requirement in requirements:
            package = requirement.split(">")[0].split("[")[0].split("=")[0].strip()
            assert package in combined, f"'{package}' from extra '{name}' is missing from [all]"
