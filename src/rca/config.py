"""Settings: rca.yaml, with ${secret:NAME} values taken from the environment or .env."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import yaml
from dotenv import find_dotenv, load_dotenv
from pydantic import BaseModel, Field, SecretStr

_SECRET = re.compile(r"\$\{secret:([A-Za-z0-9_]+)\}")
_S = TypeVar("_S", bound=BaseModel)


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


class GraphApi(BaseModel):
    """Microsoft Graph endpoints. If Microsoft moves them, change them in rca.yaml, not in code."""

    authorize: str = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"
    token: str = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
    base: str = "https://graph.microsoft.com/v1.0"
    me: str = "/me"
    recent: str = "/me/drive/recent"
    root_children: str = "/me/drive/root/children"
    shared_with_me: str = "/me/drive/sharedWithMe"
    item: str = "/me/drive/items/{item_id}"
    worksheets: str = "/me/drive/items/{item_id}/workbook/worksheets"
    range: str = "/me/drive/items/{item_id}/workbook/worksheets/{sheet}/range(address='{address}')"
    batch: str = "/$batch"


class ExcelSourceConfig(BaseModel):
    """Excel test specs, read live. Which workbook and which columns are chosen in the dashboard.

    A workbook can come from OneDrive (needs the Graph app credentials below) or from `local_dir`. Configure
    either or both; the dashboard offers whichever are available.
    """

    id: str
    type: Literal["excel"]
    # A folder the dashboard may list and read spreadsheets from. The browser never sends a path of its own, so
    # nothing outside this folder can be read.
    local_dir: Path | None = None
    client_id: str | None = None
    # Only a confidential client (Azure "Web" platform) has one. A public client ("Mobile and desktop
    # applications", the only platform that allows an http loopback redirect) uses PKCE instead.
    client_secret: SecretStr | None = None
    redirect_uri: str = "http://localhost:8000/api/excel/callback"
    tenant: str = "common"  # 'common' covers personal and work accounts; 'consumers' is personal only
    scopes: list[str] = Field(default_factory=lambda: ["offline_access", "Files.Read.All", "User.Read"])
    header_row: int = 1  # the row holding column names
    max_rows: int = 5000  # how far down a sheet's id column to scan
    api: GraphApi = Field(default_factory=GraphApi)


SourceConfig = Annotated[ConfluenceSourceConfig | ExcelSourceConfig, Field(discriminator="type")]


class LinkPatterns(BaseModel):
    """Regexes for the ids a project puts in its tests, specs and tickets.

    They're what ties a failing test to whatever documents it: the same id appears in the test, in the
    spreadsheet row and in the wiki page. Every team numbers things differently, so these are config.
    """

    # The lookarounds stop a pattern matching inside a longer id: without them, "jira" would find "FRB-04"
    # inside "E2E-FRB-04".
    test_case: str = r"(?<![\w-])E2E-[A-Z]+-\d+(?![\w-])"  # TestRail: r"(?<![\w-])C\d+(?![\w-])"
    requirement: str = r"(?<![\w-])FR-[A-Z]+-\d+(?![\w-])"
    rule: str = r"(?<![\w-])BR-\d+(?![\w-])"
    jira: str = r"(?<![\w-])[A-Z][A-Z0-9]+-\d+(?![\w-])"


class Settings(BaseModel):
    project: str
    database_url: str
    llm: LlmConfig = Field(default_factory=LlmConfig)
    links: LinkPatterns = Field(default_factory=LinkPatterns)
    sources: list[SourceConfig] = Field(default_factory=list)

    def source(self, source_id: str, expect: type[_S]) -> _S:
        """The source with this id. `expect` is its config type, so callers get a typed, checked result."""
        for source in self.sources:
            if source.id == source_id:
                if not isinstance(source, expect):
                    raise ConfigError(f"Source {source_id!r} is a {source.type} source, not {expect.__name__}")
                return source
        known = ", ".join(s.id for s in self.sources) or "none"
        raise ConfigError(f"No source {source_id!r} in rca.yaml (known: {known})")

    def sources_of(self, expect: type[_S]) -> list[_S]:
        """Every source of one type, in config order."""
        return [source for source in self.sources if isinstance(source, expect)]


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
