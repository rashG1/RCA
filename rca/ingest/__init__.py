"""Failure ingestion.

Turns whatever your CI actually produces — an Excel error sheet a QA lead
maintains by hand, Playwright's JSON reporter, a JUnit XML file — into a single
normalised :class:`~rca.core.models.FailureRecord` stream. Everything downstream
sees one shape.
"""

from .base import FailureLoader, LoadedFailures
from .registry import detect_loader, load_failures, supported_formats

__all__ = [
    "FailureLoader",
    "LoadedFailures",
    "load_failures",
    "detect_loader",
    "supported_formats",
]
