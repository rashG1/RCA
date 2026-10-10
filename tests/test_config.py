"""Settings: rca.yaml, secrets from the environment, and the Confluence API endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest

from rca.config import ConfigError, ConfluenceSourceConfig, load_settings

CONFIG = """
project: test
database_url: ${secret:TEST_DATABASE_URL}
sources:
  - id: specs
    type: confluence
    url: https://example.atlassian.net/wiki
    user: bot@example.com
    token: ${secret:TEST_ATLASSIAN_TOKEN}
    spaces: [FBZ]
"""


@pytest.fixture
def secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://example/rca")
    monkeypatch.setenv("TEST_ATLASSIAN_TOKEN", "secret-token")


def write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "rca.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_secrets_come_from_the_environment(tmp_path: Path, secrets: None) -> None:
    settings = load_settings(write_config(tmp_path, CONFIG))
    assert settings.database_url == "postgresql://example/rca"
    assert settings.source("specs", ConfluenceSourceConfig).token.get_secret_value() == "secret-token"


def test_a_missing_secret_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.setenv("TEST_ATLASSIAN_TOKEN", "secret-token")
    with pytest.raises(ConfigError, match="TEST_DATABASE_URL"):
        load_settings(write_config(tmp_path, CONFIG))


def test_confluence_api_endpoints_default_to_v2(tmp_path: Path, secrets: None) -> None:
    api = load_settings(write_config(tmp_path, CONFIG)).source("specs", ConfluenceSourceConfig).api
    assert api.spaces == "/api/v2/spaces"
    assert api.page == "/api/v2/pages/{page_id}"


def test_confluence_api_endpoints_can_be_changed_in_rca_yaml(tmp_path: Path, secrets: None) -> None:
    config = CONFIG + "    api:\n      page: /api/v3/pages/{page_id}\n"
    api = load_settings(write_config(tmp_path, config)).source("specs", ConfluenceSourceConfig).api
    assert api.page == "/api/v3/pages/{page_id}"
    assert api.spaces == "/api/v2/spaces"  # endpoints not listed keep their default
