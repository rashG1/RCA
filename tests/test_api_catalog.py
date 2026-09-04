"""Route → operation → owning component resolution.

The deterministic core of the system. If these break, CloudWatch queries go to
the wrong log groups and every downstream conclusion is built on sand.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rca.connectors.api_catalog import ApiCatalog

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def catalog() -> ApiCatalog:
    loaded = ApiCatalog()
    loaded.load_openapi([ROOT / "samples" / "openapi"])
    loaded.load_components(ROOT / "config" / "component_map.yaml")
    return loaded


class TestOperationMatching:
    def test_concrete_path_matches_its_template(self, catalog):
        operation = catalog.match_operation("POST", "/api/v1/deals/DL-8f2a41/split")
        assert operation is not None
        assert operation.operation_id == "splitDeal"

    def test_method_is_part_of_the_match(self, catalog):
        assert catalog.match_operation("GET", "/api/v1/deals/DL-1/settlement") is not None
        # A method with no documented operation on that path falls back rather
        # than silently returning the wrong verb's contract as an exact match.
        operation = catalog.match_operation("DELETE", "/api/v1/deals/DL-1/settlement")
        assert operation is None or operation.method != "DELETE"

    def test_most_specific_template_wins(self, catalog):
        # /deals/{id}/settlement must beat /deals/{id} for a settlement path.
        operation = catalog.match_operation("GET", "/api/v1/deals/DL-1/settlement")
        assert operation.path_template.endswith("/settlement")

    def test_unknown_route_returns_none(self, catalog):
        assert catalog.match_operation("GET", "/api/v1/does/not/exist") is None

    def test_documented_responses_are_captured(self, catalog):
        operation = catalog.match_operation("POST", "/api/v1/deals/DL-1/split")
        assert "422" in operation.responses
        # The contract does not permit a 500 — which is what lets the system call
        # a 500 from this endpoint a contract violation with no reasoning at all.
        assert "500" not in operation.responses


class TestComponentResolution:
    def test_declared_service_wins(self, catalog):
        operation = catalog.match_operation("GET", "/api/v1/deals/DL-1/settlement")
        component = catalog.match_component("/api/v1/deals/DL-1/settlement", operation)
        assert component.name == "imperium-settlement"
        assert component.confidence >= 0.9
        assert any("settlement" in group for group in component.log_groups)

    def test_route_pattern_resolves_without_an_operation(self, catalog):
        component = catalog.match_component("/api/v1/sessions/refresh")
        assert component is not None
        assert component.name == "imperium-identity"

    def test_double_star_matches_nested_paths(self, catalog):
        component = catalog.match_component("/api/v1/admin/system-state")
        assert component is not None
        assert component.name == "imperium-admin"

    def test_keyword_fallback_is_marked_as_weak(self, catalog):
        component = catalog.match_component("", None, keywords="settlement acknowledge")
        assert component is not None
        # A guess must never present itself with the confidence of a real match.
        assert component.confidence < 0.6

    def test_unresolvable_route_returns_none(self, catalog):
        assert catalog.match_component("/totally/unrelated/path") is None
