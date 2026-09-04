"""Layered configuration.

Precedence, lowest to highest:

    built-in defaults  <  config/rca.yaml  <  environment variables  <  CLI flags

Every value in the YAML supports ``${ENV_VAR}`` and ``${ENV_VAR:-fallback}``
interpolation, so a single config file works across dev / CI / a client site
without forking it. Secrets are never written into the YAML: the file names the
*environment variable* that holds the secret, and the loader reads it at use
time.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .errors import ConfigError

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

DEFAULT_CONFIG_PATHS = (
    Path("config/rca.yaml"),
    Path("rca.yaml"),
    Path.home() / ".config" / "rca" / "rca.yaml",
)


def _interpolate(value: Any) -> Any:
    """Recursively expand ``${VAR}`` / ``${VAR:-default}`` inside loaded YAML."""
    if isinstance(value, str):

        def repl(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            return os.environ.get(name, default if default is not None else "")

        return _ENV_PATTERN.sub(repl, value)
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    return value


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class _Section(BaseModel):
    model_config = ConfigDict(extra="allow")


# --------------------------------------------------------------------------- #


class ProjectConfig(_Section):
    name: str = "unnamed-project"
    #: Root of the application source that failures should be traced into.
    code_root: str = "./code"
    environment: str = "staging"
    #: Free-text domain context injected into prompts. A trading platform and a
    #: healthcare portal need very different priors; this is where you say so.
    domain_brief: str = ""


class ClaudeCLIConfig(_Section):
    """Drive Claude through the Claude Code CLI, billed against a Pro/Max seat."""

    binary: str = "claude"
    timeout_s: int = 900
    #: Passed through verbatim, e.g. ["--permission-mode", "plan"].
    extra_args: list[str] = Field(default_factory=list)
    #: Working directory for the CLI. Defaults to project.code_root so the CLI's
    #: own file tools can read the codebase directly.
    cwd: str = ""


class AnthropicConfig(_Section):
    api_key_env: str = "ANTHROPIC_API_KEY"
    base_url: str = ""


class OpenAICompatConfig(_Section):
    """Any OpenAI-compatible endpoint: Ollama, llama.cpp, vLLM, OpenRouter."""

    base_url: str = "http://localhost:11434/v1"
    api_key_env: str = "OPENAI_COMPAT_API_KEY"


class LLMConfig(_Section):
    provider: str = "claude_cli"
    model: str = "claude-opus-5"
    max_output_tokens: int = 16000
    effort: str = "high"
    #: Cache identical prompts on disk. Enormous saving while iterating on a run.
    cache: bool = True
    cache_dir: str = ".rca/llm-cache"
    claude_cli: ClaudeCLIConfig = Field(default_factory=ClaudeCLIConfig)
    anthropic: AnthropicConfig = Field(default_factory=AnthropicConfig)
    openai_compat: OpenAICompatConfig = Field(default_factory=OpenAICompatConfig)


class BudgetConfig(_Section):
    """Hard ceilings. Every run stops cleanly at the limit and reports partial
    results rather than silently spending more."""

    max_usd: float = 2.0
    max_llm_calls: int = 40
    max_tool_iterations: int = 8
    max_wall_clock_s: int = 900


class SpecsConfig(_Section):
    """Product / function specifications — the one source that gets RAG.

    Specs are prose: the words in a failure rarely match the words in the spec
    that governs it, so semantic recall genuinely pays for itself here.
    """

    enabled: bool = True
    paths: list[str] = Field(default_factory=lambda: ["samples/specs"])
    globs: list[str] = Field(default_factory=lambda: ["**/*.md", "**/*.txt", "**/*.rst"])
    index_dir: str = ".rca/index"
    top_k: int = 6
    chunk_chars: int = 1200
    chunk_overlap: int = 200
    #: Weight of the vector leg vs. the keyword leg in rank fusion (0..1).
    vector_weight: float = 0.5
    embed_model: str = "BAAI/bge-small-en-v1.5"


class E2EConfig(_Section):
    """E2E scenarios are addressed exactly, never embedded: a failure names its
    spec file and test title, so lookup is a dictionary hit."""

    enabled: bool = True
    root: str = "samples/e2e"
    globs: list[str] = Field(default_factory=lambda: ["**/*.spec.js", "**/*.spec.ts", "**/*.test.ts"])
    #: Also pull fixtures/helpers the failing spec imports.
    follow_imports: bool = True
    max_import_depth: int = 2


class ApiCatalogConfig(_Section):
    """OpenAPI + component map. Resolves an observed HTTP route to the service
    that owns it, and from there to its log groups."""

    enabled: bool = True
    openapi: list[str] = Field(default_factory=lambda: ["samples/openapi"])
    component_map: str = "config/component_map.yaml"


class CloudWatchConfig(_Section):
    enabled: bool = False
    #: "mcp" talks to an MCP server (e.g. awslabs cloudwatch-mcp-server);
    #: "boto3" queries Logs Insights directly. "auto" prefers MCP, falls back.
    mode: str = "auto"
    region: str = "${AWS_REGION:-us-east-1}"
    profile: str = ""
    mcp_server: str = "cloudwatch"
    window_before_s: int = 120
    window_after_s: int = 60
    max_events: int = 200
    query_timeout_s: int = 90
    #: Extra Logs Insights filter appended to every generated query.
    extra_filter: str = ""
    #: Searched when no component in the map claims the failing route.
    default_log_groups: list[str] = Field(default_factory=list)


class ConfluenceConfig(_Section):
    enabled: bool = False
    base_url: str = "${CONFLUENCE_BASE_URL:-}"
    username_env: str = "CONFLUENCE_USER"
    token_env: str = "CONFLUENCE_API_TOKEN"
    spaces: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    max_pages: int = 5
    cache_dir: str = ".rca/confluence-cache"
    cache_ttl_s: int = 86400


class CodebaseConfig(_Section):
    """Agentic code search. Deliberately not RAG — identifiers are exact tokens,
    and ripgrep over a live tree can never go stale the way an index does."""

    enabled: bool = True
    root: str = ""  # defaults to project.code_root
    ignore: list[str] = Field(
        default_factory=lambda: [
            "node_modules", ".git", "dist", "build", "coverage",
            "venv", ".venv", "__pycache__", "test-results", "playwright-report",
        ]
    )
    max_results: int = 40
    max_file_bytes: int = 200_000
    context_lines: int = 4


class HistoryConfig(_Section):
    enabled: bool = True
    db: str = ".rca/history.db"
    #: A fingerprint seen on this many distinct days is treated as a known flake.
    flake_days_threshold: int = 3


class SourcesConfig(_Section):
    product_specs: SpecsConfig = Field(default_factory=SpecsConfig)
    e2e: E2EConfig = Field(default_factory=E2EConfig)
    api_catalog: ApiCatalogConfig = Field(default_factory=ApiCatalogConfig)
    cloudwatch: CloudWatchConfig = Field(default_factory=CloudWatchConfig)
    confluence: ConfluenceConfig = Field(default_factory=ConfluenceConfig)
    codebase: CodebaseConfig = Field(default_factory=CodebaseConfig)
    history: HistoryConfig = Field(default_factory=HistoryConfig)


class RedactionConfig(_Section):
    """Scrub secrets before anything leaves the machine.

    On by default. Turning it off is a deliberate, logged decision.
    """

    enabled: bool = True
    extra_patterns: list[str] = Field(default_factory=list)
    keep_last: int = 4


class ReportConfig(_Section):
    formats: list[str] = Field(default_factory=lambda: ["markdown", "html", "json"])
    out_dir: str = "reports"
    #: Include the full evidence appendix. Off makes a report shareable with
    #: people who should not see raw production logs.
    include_evidence: bool = True


class MCPConfig(_Section):
    """External MCP servers this system may call.

    Keyed by name, referenced from the source that uses them (for example
    ``sources.cloudwatch.mcp_server: cloudwatch``). Pointing the system at an
    MCP fleet a client already runs is usually less work than configuring each
    vendor SDK separately.
    """

    servers: dict[str, dict[str, Any]] = Field(default_factory=dict)


class IngestConfig(_Section):
    #: canonical field -> additional column headers that mean it. Lets a client
    #: keep their own spreadsheet vocabulary instead of renaming columns.
    extra_aliases: dict[str, list[str]] = Field(default_factory=dict)


class TriageConfig(_Section):
    #: Ask the model to classify when deterministic rules are unsure.
    llm_fallback: bool = True
    #: Rules at or above this score win outright and skip the model.
    rule_confidence_floor: float = 0.7
    max_clusters: int = 12
    taxonomy_file: str = "config/taxonomy.yaml"
    prompts_dir: str = "config/prompts"


class Config(_Section):
    project: ProjectConfig = Field(default_factory=ProjectConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    triage: TriageConfig = Field(default_factory=TriageConfig)
    ingest: IngestConfig = Field(default_factory=IngestConfig)
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    redaction: RedactionConfig = Field(default_factory=RedactionConfig)
    report: ReportConfig = Field(default_factory=ReportConfig)

    #: Directory the config was loaded from; relative paths resolve against it.
    base_dir: Path = Field(default_factory=Path.cwd, exclude=True)
    source_path: Path | None = Field(default=None, exclude=True)

    def resolve(self, path: str | Path) -> Path:
        """Resolve a config-relative path to an absolute one."""
        p = Path(path).expanduser()
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    @property
    def code_root(self) -> Path:
        root = self.sources.codebase.root or self.project.code_root
        return self.resolve(root)


# --------------------------------------------------------------------------- #


def find_config(explicit: str | Path | None = None) -> Path | None:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.exists():
            raise ConfigError(f"Config file not found: {path}")
        return path
    for candidate in DEFAULT_CONFIG_PATHS:
        if candidate.exists():
            return candidate
    return None


def load_config(
    path: str | Path | None = None,
    overrides: dict[str, Any] | None = None,
) -> Config:
    """Build the effective configuration.

    ``overrides`` is a nested dict, normally assembled from CLI flags, and wins
    over everything in the file.
    """
    resolved = find_config(path)
    data: dict[str, Any] = {}

    if resolved is not None:
        try:
            raw = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"Could not parse {resolved}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{resolved} must contain a YAML mapping at the top level.")
        data = _interpolate(raw)

    if overrides:
        data = _deep_merge(data, {k: v for k, v in overrides.items() if v is not None})

    try:
        config = Config.model_validate(data)
    except Exception as exc:  # pydantic ValidationError
        raise ConfigError(f"Invalid configuration: {exc}") from exc

    config.source_path = resolved
    config.base_dir = resolved.parent.parent.resolve() if resolved else Path.cwd()
    # A config at ./rca.yaml sits at the project root, not one level below it.
    if resolved and resolved.parent.name != "config":
        config.base_dir = resolved.parent.resolve()
    return config
