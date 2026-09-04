"""Redaction and path containment.

Both of these are security boundaries rather than features. Evidence comes from
production logs and is then handed to a model; secrets must not survive that
trip, and a path a model asked for must not be able to escape the project.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rca.core.config import load_config
from rca.core.redaction import Redactor
from rca.engine.collector import Collector
from rca.engine.toolbelt import Toolbelt
from rca.core.events import EventBus

ROOT = Path(__file__).resolve().parents[1]


class TestRedaction:
    def test_removes_bearer_tokens_and_jwts(self):
        redactor = Redactor()
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0cmFkZXIifQ.7Hk3nQZxLmPqRstUvWxYz01"
        scrubbed = redactor.scrub(f"Authorization: Bearer {jwt}")
        assert jwt not in scrubbed
        assert "<" in scrubbed  # a placeholder took its place

    def test_removes_cloud_credentials(self):
        redactor = Redactor()
        scrubbed = redactor.scrub("key=AKIAIOSFODNN7EXAMPLE and sk-ant-api03-abcdefghijklmnop")
        assert "AKIAIOSFODNN7EXAMPLE" not in scrubbed
        assert "sk-ant-api03-abcdefghijklmnop" not in scrubbed

    def test_same_secret_gets_the_same_placeholder(self):
        # The model must still be able to reason that one token appeared twice,
        # without ever seeing the token.
        redactor = Redactor()
        scrubbed = redactor.scrub(
            "AKIAIOSFODNN7EXAMPLE called, then AKIAIOSFODNN7EXAMPLE again"
        )
        placeholders = [part for part in scrubbed.split() if part.startswith("<")]
        assert len(placeholders) == 2
        assert placeholders[0] == placeholders[1]

    def test_leaves_ordinary_evidence_intact(self):
        text = "Timed out after 20000ms waiting for deal DL-8f2a41 to reach SETTLED"
        assert Redactor().scrub(text) == text

    def test_scrubs_nested_structures(self):
        redactor = Redactor()
        scrubbed = redactor.scrub_obj({"headers": ["Bearer eyJhbGciOiJIUzI1NiJ9.abcdefgh.ijklmnop"]})
        assert "eyJhbGciOiJIUzI1NiJ9" not in str(scrubbed)

    def test_disabled_redactor_is_a_pass_through(self):
        assert Redactor(enabled=False).scrub("sk-ant-api03-secretvaluehere") == (
            "sk-ant-api03-secretvaluehere"
        )


class TestToolbeltPathSafety:
    @pytest.fixture
    def toolbelt(self) -> Toolbelt:
        config = load_config(ROOT / "config" / "rca.yaml")
        return Toolbelt(config, Collector(config, EventBus()), EventBus())

    def test_resolves_a_legitimate_project_path(self, toolbelt):
        assert toolbelt._safe_path("services/settlement/settlementWorker.js") is not None

    @pytest.mark.parametrize(
        "attempt",
        [
            "../../../../Windows/System32/drivers/etc/hosts",
            "../../../etc/passwd",
            "/etc/passwd",
            "C:/Windows/win.ini",
            "code/../../../../secrets.txt",
        ],
    )
    def test_refuses_paths_outside_the_project(self, toolbelt, attempt):
        # Prompt injection in a log line must not become arbitrary file read.
        assert toolbelt._safe_path(attempt) is None

    def test_unknown_action_returns_a_correctable_error(self, toolbelt):
        from rca.connectors.base import CollectionContext
        from rca.core.models import FailureCluster, FailureRecord

        cluster = FailureCluster(
            fingerprint="x", signature="x", records=[FailureRecord(id="r", error_message="e")]
        )
        context = CollectionContext(config=toolbelt.config, bus=EventBus())
        evidence, error = toolbelt.execute("rm_rf", {"path": "/"}, cluster, context)

        assert evidence == []
        assert "Unknown action" in error  # readable by the model, not an exception
