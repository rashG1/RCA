"""API catalog — the bridge from a failing HTTP call to the component that owns it.

This connector is the answer to the hardest practical question in automated RCA:
*a test failed, so whose logs do I read?* Guessing a log group from a URL is how
these systems waste their budget. Instead:

    POST /api/v1/deals/8f2a-…/split          observed in the failing test
      │
      ├─ matched against OpenAPI path templates  →  POST /api/v1/deals/{dealId}/split
      │                                             operationId: splitDeal
      │                                             documented responses: 200, 409, 422
      │
      └─ matched against config/component_map.yaml →  service: imperium-trading
                                                      log groups: /aws/ecs/imperium-trading
                                                      source paths: services/trading/**

The resolution is deterministic and fully auditable — no model call is involved
— and it hands CloudWatch an exact log group instead of a search. It also yields
something subtly valuable: the operation's *documented* response codes. A test
that got a 500 from an endpoint whose contract only allows 200/409/422 is a
product defect by definition, and that conclusion needs no reasoning at all.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from .base import CollectionContext, Connector, ResolvedComponent

_PLACEHOLDER = re.compile(r"\{([^}/]+)\}")


@dataclass
class Operation:
    """One documented endpoint."""

    method: str
    path_template: str
    operation_id: str = ""
    summary: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    responses: dict[str, str] = field(default_factory=dict)
    parameters: list[str] = field(default_factory=list)
    request_fields: list[str] = field(default_factory=list)
    #: ``x-service`` / ``x-component`` extension, if the spec declares ownership.
    declared_service: str = ""
    source_file: str = ""

    @property
    def key(self) -> str:
        return f"{self.method} {self.path_template}"

    def matcher(self) -> re.Pattern[str]:
        escaped = re.escape(self.path_template)
        # re.escape leaves { } literal, so placeholders survive to here.
        pattern = re.sub(r"\\\{[^}/]+\\\}", r"[^/]+", escaped)
        return re.compile(f"^{pattern}/?$")

    @property
    def specificity(self) -> int:
        """Literal characters outside placeholders — higher is a tighter match."""
        return len(_PLACEHOLDER.sub("", self.path_template))

    def render(self) -> str:
        lines = [f"{self.method} {self.path_template}"]
        if self.operation_id:
            lines.append(f"operationId: {self.operation_id}")
        if self.summary:
            lines.append(f"summary: {self.summary}")
        if self.tags:
            lines.append(f"tags: {', '.join(self.tags)}")
        if self.parameters:
            lines.append(f"parameters: {', '.join(self.parameters)}")
        if self.request_fields:
            lines.append(f"request body fields: {', '.join(self.request_fields)}")
        if self.responses:
            documented = ", ".join(f"{code} ({desc})" for code, desc in sorted(self.responses.items()))
            lines.append(f"documented responses: {documented}")
        if self.description:
            lines.append(f"\n{self.description.strip()[:800]}")
        return "\n".join(lines)


@dataclass
class ComponentDefinition:
    """One backend service, from ``config/component_map.yaml``."""

    name: str
    routes: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    operation_ids: list[str] = field(default_factory=list)
    log_groups: list[str] = field(default_factory=list)
    repo_paths: list[str] = field(default_factory=list)
    owner: str = ""
    description: str = ""
    #: Free-text terms that also imply this component, e.g. "settlement".
    keywords: list[str] = field(default_factory=list)

    def route_matchers(self) -> list[re.Pattern[str]]:
        compiled = []
        for route in self.routes:
            # Accept both glob-ish (`/deals/**`) and OpenAPI-ish (`/deals/{id}`).
            pattern = re.escape(route).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
            pattern = re.sub(r"\\\{[^}/]+\\\}", r"[^/]+", pattern)
            compiled.append(re.compile(f"^{pattern}/?$", re.IGNORECASE))
        return compiled


class ApiCatalog:
    """Loaded OpenAPI operations plus the component ownership map."""

    def __init__(self) -> None:
        self.operations: list[Operation] = []
        self.components: list[ComponentDefinition] = []
        self.load_errors: list[str] = []

    # -- loading -------------------------------------------------------- #

    def load_openapi(self, paths: list[Path]) -> None:
        for path in paths:
            files = (
                [path]
                if path.is_file()
                else sorted(
                    p
                    for pattern in ("*.yaml", "*.yml", "*.json")
                    for p in path.rglob(pattern)
                )
                if path.exists()
                else []
            )
            for file in files:
                try:
                    self._load_openapi_file(file)
                except Exception as exc:  # noqa: BLE001 — one bad spec must not stop the rest
                    self.load_errors.append(f"{file.name}: {exc}")

    def _load_openapi_file(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text)
        if not isinstance(data, dict) or "paths" not in data:
            return  # not an OpenAPI document; ignore quietly

        base = ""
        servers = data.get("servers") or []
        if servers and isinstance(servers[0], dict):
            base = urlsplit(str(servers[0].get("url", ""))).path.rstrip("/")

        spec_service = str(data.get("x-service") or data.get("x-component") or "")

        for raw_path, item in (data.get("paths") or {}).items():
            if not isinstance(item, dict):
                continue
            shared_params = self._parameter_names(item.get("parameters"))
            for method, operation in item.items():
                if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                    continue
                if not isinstance(operation, dict):
                    continue
                self.operations.append(
                    Operation(
                        method=method.upper(),
                        path_template=f"{base}{raw_path}" if base else str(raw_path),
                        operation_id=str(operation.get("operationId", "")),
                        summary=str(operation.get("summary", "")),
                        description=str(operation.get("description", "")),
                        tags=[str(t) for t in (operation.get("tags") or [])],
                        responses={
                            str(code): str((body or {}).get("description", ""))
                            for code, body in (operation.get("responses") or {}).items()
                            if isinstance(body, dict) or body is None
                        },
                        parameters=shared_params + self._parameter_names(operation.get("parameters")),
                        request_fields=self._request_fields(operation, data),
                        declared_service=str(
                            operation.get("x-service") or operation.get("x-component") or spec_service
                        ),
                        source_file=path.name,
                    )
                )

    @staticmethod
    def _parameter_names(parameters: Any) -> list[str]:
        names = []
        for parameter in parameters or []:
            if isinstance(parameter, dict) and parameter.get("name"):
                required = " (required)" if parameter.get("required") else ""
                names.append(f"{parameter['name']}:{parameter.get('in', '?')}{required}")
        return names

    def _request_fields(self, operation: dict, document: dict) -> list[str]:
        body = operation.get("requestBody")
        if not isinstance(body, dict):
            return []
        content = body.get("content") or {}
        for media in ("application/json", *content.keys()):
            schema = (content.get(media) or {}).get("schema")
            if isinstance(schema, dict):
                schema = self._deref(schema, document)
                required = set(schema.get("required") or [])
                return [
                    f"{name}{'*' if name in required else ''}"
                    for name in (schema.get("properties") or {})
                ][:20]
        return []

    @staticmethod
    def _deref(schema: dict, document: dict) -> dict:
        """Resolve one level of local ``$ref``. Enough for request-body shapes."""
        ref = schema.get("$ref")
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return schema
        node: Any = document
        for part in ref[2:].split("/"):
            if not isinstance(node, dict) or part not in node:
                return schema
            node = node[part]
        return node if isinstance(node, dict) else schema

    def load_components(self, path: Path) -> None:
        if not path.exists():
            self.load_errors.append(f"component map not found: {path}")
            return
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            self.load_errors.append(f"{path.name}: {exc}")
            return

        for entry in data.get("components") or []:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            self.components.append(
                ComponentDefinition(
                    name=str(entry["name"]),
                    routes=[str(r) for r in (entry.get("routes") or [])],
                    tags=[str(t) for t in (entry.get("tags") or [])],
                    operation_ids=[str(o) for o in (entry.get("operation_ids") or [])],
                    log_groups=[str(g) for g in (entry.get("log_groups") or [])],
                    repo_paths=[str(p) for p in (entry.get("repo_paths") or [])],
                    owner=str(entry.get("owner", "")),
                    description=str(entry.get("description", "")),
                    keywords=[str(k).lower() for k in (entry.get("keywords") or [])],
                )
            )

    # -- resolution ----------------------------------------------------- #

    def match_operation(self, method: str, path: str) -> Operation | None:
        """Best matching documented operation for a concrete request path."""
        path = urlsplit(path).path or path
        path = path.rstrip("/") or "/"
        method = (method or "GET").upper()

        candidates = [
            operation
            for operation in self.operations
            if operation.method == method and operation.matcher().match(path)
        ]
        if not candidates:
            # Some sheets record the route without a method.
            candidates = [op for op in self.operations if op.matcher().match(path)]
        if not candidates:
            return None
        return max(candidates, key=lambda op: op.specificity)

    def match_component(
        self,
        path: str = "",
        operation: Operation | None = None,
        keywords: str = "",
    ) -> ResolvedComponent | None:
        """Resolve ownership, strongest signal first.

        Explicit ``operationId`` beats a route pattern, which beats an OpenAPI
        tag, which beats a keyword. Each step down loses confidence, and the
        confidence travels into the report so a reader can tell a certain
        attribution from a guess.
        """
        path = (urlsplit(path).path or path).rstrip("/") or path

        if operation and operation.declared_service:
            declared = self._by_name(operation.declared_service)
            if declared:
                return self._resolved(declared, operation.key, 0.97, "declared by x-service in the OpenAPI spec")

        if operation and operation.operation_id:
            for component in self.components:
                if operation.operation_id in component.operation_ids:
                    return self._resolved(component, operation.key, 0.95, "matched on operationId")

        if path:
            for component in self.components:
                for matcher in component.route_matchers():
                    if matcher.match(path):
                        return self._resolved(component, path, 0.9, "matched on route pattern")

        if operation and operation.tags:
            tags = {t.lower() for t in operation.tags}
            for component in self.components:
                if tags & {t.lower() for t in component.tags}:
                    return self._resolved(component, operation.key, 0.7, "matched on OpenAPI tag")

        if keywords:
            terms = set(keywords.lower().split())
            best: tuple[int, ComponentDefinition] | None = None
            for component in self.components:
                overlap = len(terms & set(component.keywords))
                if overlap and (best is None or overlap > best[0]):
                    best = (overlap, component)
            if best:
                return self._resolved(best[1], "", 0.45, "matched on keywords — weak signal")

        return None

    def _by_name(self, name: str) -> ComponentDefinition | None:
        lowered = name.lower()
        return next((c for c in self.components if c.name.lower() == lowered), None)

    @staticmethod
    def _resolved(
        component: ComponentDefinition, matched: str, confidence: float, note: str
    ) -> ResolvedComponent:
        return ResolvedComponent(
            name=component.name,
            matched_route=matched,
            log_groups=list(component.log_groups),
            repo_paths=list(component.repo_paths),
            owner=component.owner,
            confidence=confidence,
            notes=note,
        )


# --------------------------------------------------------------------------- #


class ApiCatalogConnector(Connector):
    source = EvidenceSource.API_CATALOG
    name = "api-catalog"
    #: Must run before CloudWatch — it is what resolves the log groups.
    order = 10

    def __init__(self, config) -> None:
        super().__init__(config)
        self.settings = config.sources.api_catalog
        self._catalog: ApiCatalog | None = None

    def catalog(self) -> ApiCatalog:
        if self._catalog is None:
            catalog = ApiCatalog()
            catalog.load_openapi([self.config.resolve(p) for p in self.settings.openapi])
            catalog.load_components(self.config.resolve(self.settings.component_map))
            self._catalog = catalog
        return self._catalog

    def available(self) -> tuple[bool, str]:
        if not self.settings.enabled:
            return False, "disabled in config"
        catalog = self.catalog()
        if not catalog.operations and not catalog.components:
            return False, "no OpenAPI operations and no components defined"
        status = f"{len(catalog.operations)} operations, {len(catalog.components)} components"
        if catalog.load_errors:
            status += f" ({len(catalog.load_errors)} file(s) failed to load)"
        return True, status

    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        catalog = self.catalog()
        record = cluster.representative
        evidence: list[Evidence] = []

        calls = record.api_calls or []
        if not calls and query.query:
            # The plan may carry "METHOD /path" even when no call was parsed.
            parts = query.query.split(None, 1)
            if len(parts) == 2:
                from ..core.models import ApiCall

                calls = [ApiCall(method=parts[0], path=parts[1], url=parts[1])]

        keywords = str(query.params.get("keywords", ""))

        for call in calls[:4]:
            path = call.path or urlsplit(call.url).path
            if not path:
                continue
            operation = catalog.match_operation(call.method, path)
            component = catalog.match_component(path, operation, keywords)

            if operation is None and component is None:
                self._warn(context, f"no catalog entry for {call.method} {path}")
                continue

            body_lines: list[str] = []
            if operation:
                body_lines.append(operation.render())
                if call.status is not None:
                    documented = str(call.status) in operation.responses
                    body_lines.append("")
                    if documented:
                        body_lines.append(
                            f"The observed status {call.status} IS a documented outcome "
                            f"for this operation: {operation.responses[str(call.status)]}"
                        )
                    else:
                        body_lines.append(
                            f"CONTRACT VIOLATION: status {call.status} is NOT among the "
                            f"documented responses ({', '.join(sorted(operation.responses)) or 'none declared'}). "
                            "The service returned something its own specification does not allow."
                        )
            else:
                body_lines.append(
                    f"{call.method} {path} is not present in the loaded OpenAPI specifications. "
                    "The test may be calling an undocumented or removed endpoint."
                )

            if component:
                context.add_component(component)
                body_lines += [
                    "",
                    f"Owning component: {component.name} ({component.notes}, "
                    f"confidence {component.confidence:.0%})",
                    f"Owner: {component.owner}" if component.owner else "",
                    f"Log groups: {', '.join(component.log_groups) or 'none configured'}",
                    f"Source paths: {', '.join(component.repo_paths) or 'none configured'}",
                ]
                self._log(context, f"{call.method} {path} → {component.name}")
            else:
                body_lines += [
                    "",
                    "No component in config/component_map.yaml claims this route, so "
                    "log retrieval cannot be scoped automatically.",
                ]

            evidence.append(
                self._evidence(
                    context,
                    title=f"API contract: {call.method} {path}",
                    content="\n".join(line for line in body_lines if line != ""),
                    uri=operation.source_file if operation else "",
                    score=1.0 if operation else 0.4,
                    method=call.method,
                    path=path,
                    observed_status=call.status,
                    component=component.name if component else "",
                )
            )

        return evidence
