"""Triage: fingerprint, cluster, classify, and route.

This is the layer that answers "what kind of failure is this, and therefore
which sources should I go and read?" — the decision that makes the difference
between an investigation that costs three queries and one that costs thirty.
"""

from .classifier import Classifier
from .fingerprint import cluster_failures, fingerprint, normalise_message
from .planner import Planner
from .taxonomy import Taxonomy, TaxonomyRule

__all__ = [
    "fingerprint",
    "normalise_message",
    "cluster_failures",
    "Taxonomy",
    "TaxonomyRule",
    "Classifier",
    "Planner",
]
