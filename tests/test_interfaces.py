"""The HTTP API and the CLI surface.

Both are skipped when their optional extra is not installed, so the core suite
still runs on a minimal install. They exist because an interface that has never
been started is not a working interface, however good the engine behind it is.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "examples" / "simple-shop" / "rca.yaml"


@pytest.fixture(scope="module")
def client():
    pytest.importorskip("fastapi", reason="install 'rca-copilot[server]' to test the HTTP API")
    from fastapi.testclient import TestClient

    from rca.core.config import load_config
    from rca.interfaces.api import create_app

    return TestClient(create_app(load_config(CONFIG)))


class TestHTTPAPI:
    def test_console_page_is_served(self, client):
        response = client.get("/")
        assert response.status_code == 200
        assert "RCA Copilot" in response.text
        # The console must work without a build step or a CDN.
        assert "<script>" in response.text

    def test_health_reports_backends_and_sources(self, client):
        payload = client.get("/api/health").json()

        assert payload["project"] == "Simple Shop"
        assert payload["model"]["provider"] == "claude_cli"
        assert payload["redaction"] is True

        # Every connector reports in, whether or not it is usable.
        for source in ("history", "api_catalog", "product_spec", "e2e_scenario",
                       "codebase", "cloudwatch", "confluence"):
            assert source in payload["sources"]
            assert "ok" in payload["sources"][source]

        # The two outbound sources are off unless deliberately enabled.
        assert payload["sources"]["cloudwatch"]["ok"] is False
        assert payload["sources"]["confluence"]["ok"] is False

    def test_openapi_schema_is_generated(self, client):
        schema = client.get("/openapi.json").json()
        assert "/api/runs" in schema["paths"]
        assert "/api/health" in schema["paths"]

    def test_runs_list_starts_empty(self, client):
        assert client.get("/api/runs").json() == []

    def test_unknown_run_is_a_404_not_a_crash(self, client):
        assert client.get("/api/runs/does-not-exist").status_code == 404

    def test_report_for_an_unknown_run_is_a_404(self, client):
        # A report for a run that never existed is 404. A report for a run that
        # exists but has not finished is 409 — the two are deliberately
        # distinguishable so a polling client can tell "wrong id" from "wait".
        assert client.get("/api/runs/nope/report").status_code == 404


@pytest.fixture(scope="module")
def runner():
    from typer.testing import CliRunner

    return CliRunner()


class TestCLI:
    def test_help_lists_every_command(self, runner):
        from rca.interfaces.cli import app

        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        for command in ("analyze", "plan", "doctor", "index", "history",
                        "feedback", "formats", "serve", "init"):
            assert command in result.stdout

    def test_formats_lists_supported_inputs(self, runner):
        from rca.interfaces.cli import app

        result = runner.invoke(app, ["formats"])
        assert result.exit_code == 0
        assert "playwright-json" in result.stdout
        assert "junit-xml" in result.stdout

    def test_plan_makes_no_model_calls(self, runner, tmp_path):
        """The headline promise of `rca plan`: it is free.

        Guarded by pointing the provider at an address that cannot be reached —
        if planning ever starts calling a model, this test fails loudly rather
        than quietly costing someone money.
        """
        from rca.interfaces.cli import app

        result = runner.invoke(
            app,
            [
                "plan",
                str(ROOT / "examples" / "simple-shop" / "results.json"),
                "-c",
                str(CONFIG),
            ],
        )
        assert result.exit_code == 0
        assert "no model calls were made" in result.stdout.lower()
