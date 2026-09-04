"""Taxonomy matching, planning, and budget enforcement."""

from __future__ import annotations

from pathlib import Path

import pytest

from rca.core.budget import Budget
from rca.core.config import load_config
from rca.core.errors import BudgetExceeded
from rca.core.models import ApiCall, EvidenceSource, FailureCluster, FailureRecord
from rca.llm.base import extract_json
from rca.triage.planner import Planner
from rca.triage.taxonomy import Taxonomy

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def taxonomy() -> Taxonomy:
    return Taxonomy.load(ROOT / "config" / "taxonomy.yaml")


def cluster_for(message: str, **kwargs) -> FailureCluster:
    record = FailureRecord(id="r", error_message=message, **kwargs)
    return FailureCluster(fingerprint="fp", signature=message[:80], records=[record])


class TestTaxonomy:
    @pytest.mark.parametrize(
        "message,expected",
        [
            ("Timed out after 20000ms waiting for deal DL-1 to reach SETTLED", "timeout"),
            ("locator.click: Timeout 15000ms exceeded waiting for getByTestId('x')", "locator_failure"),
            ("connect ECONNREFUSED 10.4.2.19:8443", "network_error"),
            ("Request failed with status code 401 - session_expired", "auth_failure"),
            ("expect(received).toBe(expected) Expected: 403 Received: 200", "assertion_mismatch"),
            ("element is not attached to the DOM", "race_condition"),
            ("Target crashed, browser has been closed", "browser_crash"),
            ("Cannot find module '../fixtures/trading'", "environment_config"),
        ],
    )
    def test_recognises_common_playwright_failures(self, taxonomy, message, expected):
        rule, score = taxonomy.classify(FailureRecord(id="r", error_message=message))
        assert rule is not None, f"nothing matched: {message}"
        assert rule.id == expected
        assert score >= 0.7  # above the floor, so no model call is needed

    def test_status_code_alone_classifies(self, taxonomy):
        record = FailureRecord(
            id="r",
            error_message="the call did not succeed",
            api_calls=[ApiCall(path="/api/v1/deals/DL-1/split", status=503)],
        )
        rule, score = taxonomy.classify(record)
        assert rule.id == "http_server_error"
        assert score > 0

    @pytest.mark.parametrize(
        "message",
        [
            "expect(received).toBe(expected) Expected: 403 Received: 200",
            "expect(response.status()).toBe(403) failed — got 200",
            "Expected: 422 Received: 200",
        ],
    )
    def test_a_status_code_in_the_expected_position_is_an_assertion(self, taxonomy, message):
        # The test was checking that a rejection happens, not reporting one it
        # received. Routing this to the 4xx or auth categories would hand the
        # analysis a focus describing something that never occurred.
        rule, _ = taxonomy.classify(FailureRecord(id="r", error_message=message))
        assert rule.id == "assertion_mismatch"

    def test_a_received_4xx_still_classifies_as_auth(self, taxonomy):
        rule, _ = taxonomy.classify(
            FailureRecord(
                id="r",
                error_message="expect(response.status()).toBe(200) Expected: 200 Received: 401",
            )
        )
        assert rule.id == "auth_failure"

    def test_unrecognised_failure_returns_no_rule(self, taxonomy):
        rule, score = taxonomy.classify(
            FailureRecord(id="r", error_message="something entirely idiosyncratic happened")
        )
        assert rule is None and score == 0.0

    def test_every_category_declares_a_focus(self, taxonomy):
        # The focus is what stops an investigation wandering; a category without
        # one silently degrades the analysis.
        missing = [rule.id for rule in taxonomy.rules if not rule.focus.strip()]
        assert missing == []


class TestPlanner:
    def test_server_error_routes_to_catalog_and_logs(self, taxonomy):
        cluster = cluster_for(
            "Request failed with status code 500",
            api_calls=[ApiCall(method="POST", path="/api/v1/deals/DL-1/split", status=500)],
            correlation_ids=["e2e-abc123def456"],
        )
        cluster.category = "http_server_error"
        plan = Planner(taxonomy).plan(cluster)

        sources = plan.sources()
        assert EvidenceSource.API_CATALOG in sources
        assert EvidenceSource.CLOUDWATCH in sources

        logs = next(q for q in plan.queries if q.source == EvidenceSource.CLOUDWATCH)
        assert logs.query == "e2e-abc123def456"  # scoped precisely, not by time

    def test_source_is_skipped_when_the_failure_cannot_address_it(self, taxonomy):
        # No API call and no correlation id ⇒ nothing to query CloudWatch with.
        cluster = cluster_for("locator.click: Timeout 15000ms exceeded")
        cluster.category = "locator_failure"
        plan = Planner(taxonomy).plan(cluster)
        assert EvidenceSource.API_CATALOG not in plan.sources()

    def test_a_5xx_pulls_in_logs_whatever_the_category_says(self, taxonomy):
        # Adaptive routing: the evidence earns the source, not just the label.
        cluster = cluster_for(
            "expect(received).toBe(expected)",
            api_calls=[ApiCall(method="POST", path="/api/v1/deals/DL-1/split", status=502)],
        )
        cluster.category = "assertion_mismatch"
        plan = Planner(taxonomy).plan(cluster)
        assert EvidenceSource.CLOUDWATCH in plan.sources()

    def test_missing_correlation_id_is_recorded_as_a_note(self, taxonomy):
        cluster = cluster_for(
            "Request failed with status code 500",
            api_calls=[ApiCall(method="POST", path="/api/v1/deals/DL-1/split", status=500)],
        )
        cluster.category = "http_server_error"
        plan = Planner(taxonomy).plan(cluster)
        assert any("correlation id" in note for note in plan.notes)

    def test_history_is_always_consulted(self, taxonomy):
        cluster = cluster_for("anything at all")
        cluster.category = "unknown"
        assert EvidenceSource.HISTORY in Planner(taxonomy).plan(cluster).sources()


class TestBudget:
    def test_stops_at_the_call_ceiling(self):
        budget = Budget(max_llm_calls=2, max_usd=100)
        budget.charge("claude-opus-5", 100, 100)
        budget.check()  # still fine
        budget.charge("claude-opus-5", 100, 100)
        with pytest.raises(BudgetExceeded):
            budget.check()

    def test_stops_at_the_spend_ceiling(self):
        budget = Budget(max_usd=0.01, max_llm_calls=1000)
        budget.charge("claude-opus-5", 1_000_000, 1_000_000)
        with pytest.raises(BudgetExceeded):
            budget.check()

    def test_subscription_backends_are_not_charged(self):
        budget = Budget(max_usd=0.0001, metered=False)
        budget.charge("claude-opus-5", 1_000_000, 1_000_000)
        assert budget.spent_usd == 0.0
        budget.check()  # a subscription seat has no dollar ceiling to hit


class TestJSONExtraction:
    @pytest.mark.parametrize(
        "text",
        [
            '{"status": "concluded"}',
            '```json\n{"status": "concluded"}\n```',
            'Here is my answer:\n{"status": "concluded"}\nHope that helps.',
            '{"status": "concluded",}',  # trailing comma
        ],
    )
    def test_recovers_json_from_real_model_output(self, text):
        assert extract_json(text) == {"status": "concluded"}

    def test_returns_none_when_there_is_no_json(self):
        assert extract_json("I could not determine the cause.") is None
