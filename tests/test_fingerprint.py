"""Fingerprinting and clustering.

These tests pin the behaviour the whole system's economics depend on: the same
problem seen N times must collapse to one fingerprint, and two genuinely
different problems must not.
"""

from __future__ import annotations

from rca.core.models import ApiCall, FailureRecord
from rca.triage.fingerprint import cluster_failures, fingerprint, normalise_message


def record(message: str, **kwargs) -> FailureRecord:
    return FailureRecord(id=kwargs.pop("id", "F-test"), error_message=message, **kwargs)


class TestNormalisation:
    def test_strips_uuids_and_timestamps(self):
        text = normalise_message(
            "Deal 550e8400-e29b-41d4-a716-446655440000 failed at 2026-09-02T14:02:11Z"
        )
        assert "550e8400" not in text
        assert "2026-09-02" not in text
        assert "<UUID>" in text and "<TS>" in text

    def test_collapses_mixed_alphanumeric_identifiers(self):
        # This is what makes "the same failure on a different record" collapse.
        first = normalise_message("waiting for deal DL-8f2a41 to reach SETTLED")
        second = normalise_message("waiting for deal DL-77bd09 to reach SETTLED")
        assert first == second

    def test_collapses_enum_state_lists(self):
        # Observed leg states are data; the shape of the failure is the same.
        first = normalise_message("legs=SETTLED,PENDING_SETTLEMENT")
        second = normalise_message("legs=SETTLED,CONFIRMED,PENDING_SETTLEMENT")
        assert first == second

    def test_keeps_a_single_state_name(self):
        # One state name genuinely identifies the failure and must survive.
        assert "SETTLED" in normalise_message("expected parent to reach SETTLED")

    def test_keeps_http_status_codes(self):
        assert "500" in normalise_message("Request failed with status code 500")


class TestFingerprint:
    def test_same_failure_different_ids_matches(self):
        a, _ = fingerprint(record("Timed out waiting for deal DL-8f2a41 to reach SETTLED"))
        b, _ = fingerprint(record("Timed out waiting for deal DL-77bd09 to reach SETTLED"))
        assert a == b

    def test_different_status_codes_do_not_match(self):
        # A 401 and a 503 on the same call are unrelated problems.
        a, _ = fingerprint(
            record("Request failed", api_calls=[ApiCall(path="/deals", status=401)])
        )
        b, _ = fingerprint(
            record("Request failed", api_calls=[ApiCall(path="/deals", status=503)])
        )
        assert a != b

    def test_different_project_frames_do_not_match(self):
        # Identical assertion text raised from different code is two bugs.
        a, _ = fingerprint(
            record("expected true, got false", stack_trace="    at splitDeal (/app/split.js:12:3)")
        )
        b, _ = fingerprint(
            record("expected true, got false", stack_trace="    at settle (/app/settle.js:44:1)")
        )
        assert a != b

    def test_ignores_node_modules_frames(self):
        # The top *project* frame is what identifies a failure; library frames vary.
        a, _ = fingerprint(
            record(
                "boom",
                stack_trace="    at x (/app/node_modules/p/a.js:1:1)\n    at go (/app/s.js:9:1)",
            )
        )
        b, _ = fingerprint(
            record(
                "boom",
                stack_trace="    at y (/app/node_modules/q/b.js:5:2)\n    at go (/app/s.js:9:1)",
            )
        )
        assert a == b


class TestClustering:
    def test_groups_and_orders_by_size(self):
        records = [
            record("Timed out waiting for deal DL-1a2b3c to reach SETTLED", id="a"),
            record("Timed out waiting for deal DL-4d5e6f to reach SETTLED", id="b"),
            record("Timed out waiting for deal DL-7g8h9i to reach SETTLED", id="c"),
            record("connect ECONNREFUSED 10.4.2.19:8443", id="d"),
        ]
        clusters = cluster_failures(records)

        assert len(clusters) == 2
        assert clusters[0].count == 3  # largest first — that is what a reader wants
        assert clusters[1].count == 1

    def test_representative_prefers_the_richest_record(self):
        thin = record("Timed out waiting for deal DL-1a2b3c", id="thin")
        rich = record(
            "Timed out waiting for deal DL-4d5e6f",
            id="rich",
            correlation_ids=["e2e-abc123def456"],
            api_calls=[ApiCall(path="/deals", method="GET")],
        )
        cluster = cluster_failures([thin, rich])[0]
        assert cluster.representative.id == "rich"

    def test_empty_input_is_not_an_error(self):
        assert cluster_failures([]) == []
