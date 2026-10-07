"""Settings: rca.yaml, with ${secret:NAME} values taken from the environment or .env."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import find_dotenv, load_dotenv
from pydantic import BaseModel, Field, SecretStr

_SECRET = re.compile(r"\$\{secret:([A-Za-z0-9_]+)\}")


class ConfigError(Exception):
    pass


class LlmConfig(BaseModel):
    base_url: str = "http://127.0.0.1:11434"
    embed_model: str = "nomic-embed-text"
    embed_dims: int = 768  # must match vector(768) in migrations/001_index.sql
    embed_on_cpu: bool = True  # keeps the GPU for the chat model; some GPUs can't run 16-bit embedding models
    document_prefix: str = "search_document: "  # task prefixes that nomic-embed-text expects
    query_prefix: str = "search_query: "


class ConfluenceApi(BaseModel):
    """Confluence REST endpoints, relative to the source url. If Atlassian moves its API, change them in rca.yaml."""

    spaces: str = "/api/v2/spaces"
    space_pages: str = "/api/v2/spaces/{space_id}/pages"
    pages: str = "/api/v2/pages"
    page: str = "/api/v2/pages/{page_id}"
    page_labels: str = "/api/v2/pages/{page_id}/labels"


class ConfluenceSourceConfig(BaseModel):
    id: str
    type: Literal["confluence"]
    url: str
    user: str
    token: SecretStr
    spaces: list[str]
    max_removal_ratio: float = 0.5  # a sync that would remove a larger share of pages is blocked
    api: ConfluenceApi = Field(default_factory=ConfluenceApi)


class Settings(BaseModel):
    project: str
    database_url: str
    llm: LlmConfig = Field(default_factory=LlmConfig)
    sources: list[ConfluenceSourceConfig] = Field(default_factory=list)

    def source(self, source_id: str) -> ConfluenceSourceConfig:
        for source in self.sources:
            if source.id == source_id:
                return source
        known = ", ".join(s.id for s in self.sources) or "none"
        raise ConfigError(f"No source {source_id!r} in rca.yaml (known: {known})")


def load_settings(path: Path | None = None) -> Settings:
    path = path or Path(os.environ.get("RCA_CONFIG", "rca.yaml"))
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    load_dotenv(find_dotenv(usecwd=True))
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Settings.model_validate(_resolve_secrets(raw))


def _resolve_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _resolve_secrets(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_secrets(item) for item in value]
    if isinstance(value, str):
        return _SECRET.sub(_secret, value)
    return value


def _secret(match: re.Match[str]) -> str:
    name = match.group(1)
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"Secret {name} is not set. Add it to .env or the environment.")
    return value
