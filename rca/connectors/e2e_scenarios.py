"""E2E scenario catalog — exact lookup, no embeddings.

A failure already names its spec file and test title, so retrieving the scenario
is a dictionary lookup, not a search problem. Embedding test code would only add
a chance of returning the wrong test.

What this connector contributes that a raw file read does not:

* it extracts **only the failing test's body**, not the whole 900-line spec, so
  the model reads the twelve lines that matter;
* it follows the spec's **imports** — fixtures, page objects, API helpers —
  because in practice the bug is in the shared helper far more often than in the
  test that tripped over it;
* it surfaces **setup hooks** (``beforeEach``/``beforeAll``), which is where
  test-data problems actually live.

Playwright is the default dialect, but the patterns cover Jest, Mocha, Vitest
and Cypress, which all share the ``describe``/``it``/``test`` vocabulary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from .base import CollectionContext, Connector

_TEST = re.compile(
    r"""(?P<kind>test|it)\s*(?:\.\s*(?:only|skip|fixme|failing)\s*)?\(\s*"""
    r"""(?P<quote>['"`])(?P<title>(?:\\.|(?!\2).)*)\2""",
    re.VERBOSE,
)
_DESCRIBE = re.compile(
    r"""(?:describe|test\s*\.\s*describe|suite)\s*(?:\.\s*\w+\s*)?\(\s*"""
    r"""(?P<quote>['"`])(?P<title>(?:\\.|(?!\1).)*)\1""",
    re.VERBOSE,
)
_HOOK = re.compile(r"\b(beforeEach|beforeAll|afterEach|afterAll|before|after)\s*\(")
_IMPORT = re.compile(
    r"""(?:import\s+(?:[\w*{},\s]+\s+from\s+)?|require\s*\(\s*)(['"])(?P<path>[^'"]+)\1"""
)


@dataclass
class Scenario:
    title: str
    spec_file: Path
    describe_path: str = ""
    start_line: int = 0
    body: str = ""


@dataclass
class SpecFile:
    path: Path
    text: str = ""
    scenarios: list[Scenario] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)


def _extract_block(text: str, from_index: int, max_chars: int = 6000) -> tuple[str, int]:
    """Return the balanced ``{...}`` block starting at/after ``from_index``.

    Brace counting is naive about braces inside strings and comments, so the
    result is capped and treated as a best-effort excerpt rather than a parse.
    Pulling in a full JS parser to fix that would add a heavyweight dependency
    for a marginal gain on input a human is going to read anyway.
    """
    opening = text.find("{", from_index)
    if opening == -1:
        return "", 0
    depth = 0
    for index in range(opening, min(len(text), opening + max_chars)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[opening : index + 1], index + 1
    return text[opening : opening + max_chars] + "\n… [block truncated]", opening + max_chars


class E2EScenarioConnector(Connector):
    source = EvidenceSource.E2E
    name = "e2e-scenarios"
    order = 30

    def __init__(self, config) -> None:
        super().__init__(config)
        self.settings = config.sources.e2e
        self.root = config.resolve(self.settings.root)
        self._catalog: dict[Path, SpecFile] | None = None

    def available(self) -> tuple[bool, str]:
        if not self.settings.enabled:
            return False, "disabled in config"
        if not self.root.exists():
            return False, f"e2e root does not exist: {self.root}"
        catalog = self.catalog()
        total = sum(len(spec.scenarios) for spec in catalog.values())
        return True, f"{len(catalog)} spec file(s), {total} scenario(s) under {self.root}"

    # ------------------------------------------------------------------ #

    def catalog(self) -> dict[Path, SpecFile]:
        if self._catalog is not None:
            return self._catalog

        catalog: dict[Path, SpecFile] = {}
        if self.root.exists():
            for pattern in self.settings.globs:
                for path in self.root.glob(pattern):
                    if path.is_file() and path not in catalog:
                        parsed = self._parse(path)
                        if parsed:
                            catalog[path] = parsed
        self._catalog = catalog
        return catalog

    def _parse(self, path: Path) -> SpecFile | None:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

        spec = SpecFile(path=path, text=text)
        spec.imports = [
            match.group("path")
            for match in _IMPORT.finditer(text)
            if match.group("path").startswith(".")
        ]

        describes = [(m.start(), m.group("title")) for m in _DESCRIBE.finditer(text)]
        for match in _TEST.finditer(text):
            enclosing = [title for position, title in describes if position < match.start()]
            spec.scenarios.append(
                Scenario(
                    title=match.group("title"),
                    spec_file=path,
                    describe_path=" › ".join(enclosing[-2:]),
                    start_line=text.count("\n", 0, match.start()) + 1,
                )
            )
        return spec

    # ------------------------------------------------------------------ #

    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        record = cluster.representative
        catalog = self.catalog()
        if not catalog:
            self._warn(context, f"no spec files found under {self.root}")
            return []

        spec = self._find_spec(record.spec_file, catalog)
        if spec is None:
            spec = self._find_by_title(record.test_title, catalog)
        if spec is None:
            self._warn(
                context,
                f"could not locate a spec for '{record.spec_file or record.test_title}'",
            )
            return []

        evidence: list[Evidence] = []
        scenario = self._find_scenario(spec, record.test_title)

        if scenario is not None:
            body, _ = _extract_block(spec.text, spec.text.find(scenario.title))
            hooks = self._hooks(spec)
            content = (
                f"// {self._display(spec.path)}:{scenario.start_line}\n"
                + (f"// suite: {scenario.describe_path}\n" if scenario.describe_path else "")
                + f"test('{scenario.title}') {body}"
                + (f"\n\n// --- setup hooks in this file ---\n{hooks}" if hooks else "")
            )
            evidence.append(
                self._evidence(
                    context,
                    title=f"E2E scenario: {scenario.title}",
                    content=content,
                    uri=f"{self._display(spec.path)}#L{scenario.start_line}",
                    score=1.0,
                    spec_file=self._display(spec.path),
                    line=scenario.start_line,
                )
            )
            self._log(context, f"found scenario '{scenario.title}' in {spec.path.name}")
        else:
            # The exact test was not found; the file itself is still the context.
            evidence.append(
                self._evidence(
                    context,
                    title=f"E2E spec file: {spec.path.name}",
                    content=spec.text[:6000],
                    uri=self._display(spec.path),
                    score=0.6,
                    spec_file=self._display(spec.path),
                    note="exact test title not matched; whole file included",
                )
            )

        if self.settings.follow_imports:
            evidence.extend(self._collect_imports(spec, context))
        return evidence

    # ------------------------------------------------------------------ #

    def _find_spec(self, spec_file: str, catalog: dict[Path, SpecFile]) -> SpecFile | None:
        """Match on longest shared path suffix.

        Reports record paths inconsistently — absolute, CI-relative, or bare
        filename — so suffix matching is the only thing that works across all
        three, and the longest match wins to disambiguate same-named files in
        different directories.
        """
        if not spec_file:
            return None
        wanted = [p for p in Path(spec_file.replace("\\", "/")).parts if p not in {".", ""}]
        if not wanted:
            return None

        best: tuple[int, SpecFile] | None = None
        for path, spec in catalog.items():
            parts = list(path.parts)
            overlap = 0
            while (
                overlap < len(wanted)
                and overlap < len(parts)
                and wanted[-1 - overlap].lower() == parts[-1 - overlap].lower()
            ):
                overlap += 1
            if overlap and (best is None or overlap > best[0]):
                best = (overlap, spec)
        return best[1] if best else None

    def _find_by_title(self, title: str, catalog: dict[Path, SpecFile]) -> SpecFile | None:
        if not title:
            return None
        for spec in catalog.values():
            if any(s.title == title for s in spec.scenarios):
                return spec
        lowered = title.lower()
        for spec in catalog.values():
            if any(lowered in s.title.lower() for s in spec.scenarios):
                return spec
        return None

    def _find_scenario(self, spec: SpecFile, title: str) -> Scenario | None:
        if not title:
            return None
        exact = next((s for s in spec.scenarios if s.title == title), None)
        if exact:
            return exact
        lowered = title.lower()
        return next(
            (s for s in spec.scenarios if lowered in s.title.lower() or s.title.lower() in lowered),
            None,
        )

    def _hooks(self, spec: SpecFile) -> str:
        """Setup/teardown blocks — where test-data failures usually originate."""
        blocks = []
        for match in _HOOK.finditer(spec.text):
            body, _ = _extract_block(spec.text, match.end(), max_chars=1500)
            if body:
                blocks.append(f"{match.group(1)}(… {body}")
            if len(blocks) >= 3:
                break
        return "\n\n".join(blocks)

    def _collect_imports(self, spec: SpecFile, context: CollectionContext) -> list[Evidence]:
        """Pull in local helpers the spec depends on, breadth-first."""
        evidence: list[Evidence] = []
        seen: set[Path] = {spec.path}
        frontier = [(spec, 0)]

        while frontier and len(evidence) < 4:
            current, depth = frontier.pop(0)
            if depth >= self.settings.max_import_depth:
                continue
            for relative in current.imports[:6]:
                resolved = self._resolve_import(current.path, relative)
                if resolved is None or resolved in seen:
                    continue
                seen.add(resolved)
                try:
                    text = resolved.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                evidence.append(
                    self._evidence(
                        context,
                        title=f"E2E helper: {self._display(resolved)}",
                        content=text[:4000],
                        uri=self._display(resolved),
                        score=0.55,
                        imported_by=self._display(current.path),
                        depth=depth + 1,
                    )
                )
                parsed = self._parse(resolved)
                if parsed:
                    frontier.append((parsed, depth + 1))
                if len(evidence) >= 4:
                    break
        if evidence:
            self._log(context, f"followed {len(evidence)} import(s)")
        return evidence

    def _resolve_import(self, importer: Path, relative: str) -> Path | None:
        base = (importer.parent / relative).resolve()
        candidates = [base]
        if not base.suffix:
            candidates += [base.with_suffix(ext) for ext in (".ts", ".js", ".tsx", ".jsx", ".mjs")]
            candidates += [base / f"index{ext}" for ext in (".ts", ".js")]
        return next((c for c in candidates if c.is_file()), None)

    def _display(self, path: Path) -> str:
        for base in (self.root, self.config.base_dir):
            try:
                return str(path.relative_to(base)).replace("\\", "/")
            except ValueError:
                continue
        return str(path).replace("\\", "/")
