"""Codebase search — deliberately not RAG.

Embedding a repository is a popular idea that works badly for this job.
Identifiers are exact tokens; ``setSystemState`` and ``getSystemState`` are
near-identical in embedding space and completely different in meaning, and an
index goes stale the moment someone merges. Ripgrep over the live working tree
has neither problem: it is exact, it is current, and it is fast enough that the
question of caching never comes up.

The connector does three things in order of value:

1. **Opens the files named in the stack trace.** The failure already told us
   where it happened — reading that is strictly better than searching for it.
2. **Searches the owning component's source paths first**, using the ownership
   the API catalog resolved, so a 500 from the trading service searches the
   trading service rather than the whole monorepo.
3. **Falls back to a repo-wide symbol search** for the failure's keywords.

Ripgrep is used when present and a pure-Python walker takes over when it is not,
so the connector has no hard external dependency.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from .base import CollectionContext, Connector

#: Stack-trace frames: "at fn (/path/to/file.ts:42:9)" and "File "x.py", line 42".
_FRAME_PATTERNS = [
    re.compile(r"(?:at\s+.*?\()?((?:[A-Za-z]:)?[^\s():]+\.(?:js|jsx|ts|tsx|py|java|go|rb|cs))[:\s](\d+)"),
    re.compile(r'File "([^"]+)", line (\d+)'),
]

#: Definition sites worth surfacing when a symbol is searched for.
_DEFINITION = re.compile(
    r"(?:^|\s)(?:async\s+)?(?:function|class|const|let|var|def|func|public|private|export)\s"
)


@dataclass
class CodeHit:
    path: Path
    line: int
    text: str
    is_definition: bool = False


class CodebaseConnector(Connector):
    source = EvidenceSource.CODEBASE
    name = "codebase"
    order = 70

    def __init__(self, config) -> None:
        super().__init__(config)
        self.settings = config.sources.codebase
        self.root = config.code_root

    def available(self) -> tuple[bool, str]:
        if not self.settings.enabled:
            return False, "disabled in config"
        if not self.root.exists():
            return False, f"code root does not exist: {self.root}"
        engine = "ripgrep" if shutil.which("rg") else "python fallback (slower)"
        return True, f"{self.root} via {engine}"

    # ------------------------------------------------------------------ #

    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        record = cluster.representative
        evidence: list[Evidence] = []

        # 1. The stack trace already names the scene of the crime.
        for path, line in self._frames(record.stack_trace)[:3]:
            snippet = self._read_around(path, line)
            if snippet:
                evidence.append(
                    self._evidence(
                        context,
                        title=f"Stack frame: {self._display(path)}:{line}",
                        content=snippet,
                        uri=f"{self._display(path)}#L{line}",
                        score=0.95,
                        file=self._display(path),
                        line=line,
                    )
                )
                self._log(context, f"opened stack frame {self._display(path)}:{line}")

        # 2. Search, scoped to the owning component when one was resolved.
        scopes = [p for component in context.components() for p in component.repo_paths]
        terms = self._terms(query, cluster)
        if not terms:
            return evidence

        hits = self._search(terms, scopes)
        if not hits and scopes:
            self._log(context, "no matches within the owning component; widening to the repo")
            hits = self._search(terms, [])

        if hits:
            evidence.append(
                self._evidence(
                    context,
                    title=f"Code search: {', '.join(terms[:4])}"
                    + (f" (within {', '.join(scopes[:2])})" if scopes else ""),
                    content=self._render(hits),
                    uri=self._display(self.root),
                    score=0.7,
                    terms=terms,
                    scoped_to=scopes,
                    match_count=len(hits),
                )
            )
            self._log(context, f"{len(hits)} match(es) for {', '.join(terms[:4])}")
        else:
            self._warn(context, f"no code matches for {', '.join(terms[:4])}")
            # A miss is not the end of the road when ownership is known. The
            # guessed symbol names were wrong, but the component that owns the
            # failing route is not — so show what is actually in its source,
            # which lets the next pass name a real symbol instead of guessing again.
            listing = self._component_listing(scopes)
            if listing:
                evidence.append(
                    self._evidence(
                        context,
                        title=f"Source files in {', '.join(scopes[:2])}",
                        content=(
                            f"No match for {', '.join(terms[:6])}. These are the files the "
                            f"owning component actually contains — use read_file on one of "
                            f"them, or search for a symbol that appears here.\n\n{listing}"
                        ),
                        uri=self._display(self.root),
                        score=0.5,
                        scoped_to=scopes,
                        fallback=True,
                    )
                )
                self._log(context, f"listed the source tree of {', '.join(scopes[:2])} instead")

        return evidence

    def _component_listing(self, scopes: list[str], limit: int = 60) -> str:
        """File tree of the owning component's source paths, with symbol hints."""
        lines: list[str] = []
        for scope in scopes[:3]:
            root = self.root / scope
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if len(lines) >= limit:
                    break
                if not path.is_file() or self._ignored(path):
                    continue
                if path.suffix.lower() not in {".js", ".jsx", ".ts", ".tsx", ".py", ".java", ".go", ".rb", ".cs"}:
                    continue
                symbols = self._symbols(path)
                lines.append(
                    f"  {self._display(path)}" + (f"  —  {', '.join(symbols)}" if symbols else "")
                )
        return "\n".join(lines)

    def _symbols(self, path: Path, limit: int = 6) -> list[str]:
        """Top-level declaration names, so a listing is navigable not just a tree."""
        try:
            if path.stat().st_size > self.settings.max_file_bytes:
                return []
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        pattern = re.compile(
            r"^(?:\s*(?:export\s+)?(?:async\s+)?(?:function|class|def|func)\s+([A-Za-z_]\w*)"
            r"|\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\()",
            re.MULTILINE,
        )
        names: list[str] = []
        for match in pattern.finditer(text):
            name = match.group(1) or match.group(2)
            if name and name not in names:
                names.append(name)
            if len(names) >= limit:
                break
        return names

    # ------------------------------------------------------------------ #

    def _terms(self, query: SourceQuery, cluster: FailureCluster) -> list[str]:
        """Search terms, most discriminating first.

        Terms the caller asked for explicitly always win. That matters for
        follow-up searches: when the investigator has formed a hypothesis and
        names the symbols that would confirm it, silently substituting keywords
        re-derived from the error text answers a question nobody asked.

        Otherwise, identifiers lifted from the error text beat generic words —
        searching for ``settlementLeg`` finds the bug, searching for ``failed``
        finds the whole repository.
        """
        record = cluster.representative
        terms: list[str] = []

        for token in (query.query or "").split():
            token = token.strip("\"'`,;()[]{}")
            if len(token) > 3 and token not in terms:
                terms.append(token)
        if terms:
            return terms[:8]

        for source in (record.error_message, record.failing_step, record.test_title):
            # camelCase / PascalCase / snake_case identifiers of real length.
            for match in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{4,}\b", source or ""):
                if re.search(r"[a-z][A-Z]|_", match) and match not in terms:
                    terms.append(match)
        # Quoted literals in an assertion are usually the value that mismatched.
        for match in re.findall(r"[\"'`]([A-Za-z_][A-Za-z0-9_.-]{3,40})[\"'`]", record.error_message):
            if match not in terms:
                terms.append(match)
        return terms[:6]

    def _frames(self, stack: str) -> list[tuple[Path, int]]:
        found: list[tuple[Path, int]] = []
        for pattern in _FRAME_PATTERNS:
            for match in pattern.finditer(stack or ""):
                raw, line = match.group(1), int(match.group(2))
                if "node_modules" in raw or raw.startswith("internal/"):
                    continue
                path = self._locate(raw)
                if path and (path, line) not in found:
                    found.append((path, line))
        return found

    def _locate(self, raw: str) -> Path | None:
        """Map a stack-trace path onto a real file, absolute or repo-relative."""
        candidate = Path(raw)
        if candidate.is_absolute() and candidate.exists():
            return candidate
        direct = self.root / raw.lstrip("./\\")
        if direct.exists():
            return direct
        # Trace paths are often relative to a directory above the code root.
        matches = list(self.root.rglob(candidate.name))
        matches = [m for m in matches if not self._ignored(m)]
        return matches[0] if len(matches) == 1 else None

    def _ignored(self, path: Path) -> bool:
        parts = set(path.parts)
        return any(pattern in parts for pattern in self.settings.ignore)

    def _read_around(self, path: Path, line: int, span: int | None = None) -> str:
        span = span if span is not None else self.settings.context_lines * 3
        try:
            if path.stat().st_size > self.settings.max_file_bytes:
                return ""
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        start = max(0, line - span - 1)
        end = min(len(lines), line + span)
        width = len(str(end))
        return "\n".join(
            f"{'>' if index + 1 == line else ' '} {str(index + 1).rjust(width)} | {lines[index]}"
            for index in range(start, end)
        )

    # -- search engines -------------------------------------------------- #

    def _search(self, terms: list[str], scopes: list[str]) -> list[CodeHit]:
        roots = [self.root / s for s in scopes] or [self.root]
        roots = [r for r in roots if r.exists()] or [self.root]
        if shutil.which("rg"):
            return self._search_ripgrep(terms, roots)
        return self._search_python(terms, roots)

    def _search_ripgrep(self, terms: list[str], roots: list[Path]) -> list[CodeHit]:
        pattern = "|".join(re.escape(t) for t in terms)
        command = [
            "rg", "--line-number", "--no-heading", "--color", "never",
            "--max-count", "8", "-e", pattern,
        ]
        for ignored in self.settings.ignore:
            command += ["--glob", f"!{ignored}/**"]
        command += [str(r) for r in roots]

        try:
            result = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return self._search_python(terms, roots)

        hits: list[CodeHit] = []
        for line in (result.stdout or "").splitlines():
            # Windows paths contain a drive colon, so split from the right.
            parts = line.rsplit(":", 2)
            if len(parts) != 3:
                continue
            path_text, line_no, text = parts
            if not line_no.isdigit():
                continue
            hits.append(
                CodeHit(
                    path=Path(path_text),
                    line=int(line_no),
                    text=text.strip()[:300],
                    is_definition=bool(_DEFINITION.search(text)),
                )
            )
            if len(hits) >= self.settings.max_results:
                break
        return hits

    def _search_python(self, terms: list[str], roots: list[Path]) -> list[CodeHit]:
        pattern = re.compile("|".join(re.escape(t) for t in terms))
        suffixes = {".js", ".jsx", ".ts", ".tsx", ".py", ".java", ".go", ".rb", ".cs", ".json", ".yaml", ".yml"}
        hits: list[CodeHit] = []

        for root in roots:
            for path in root.rglob("*"):
                if len(hits) >= self.settings.max_results:
                    return hits
                if not path.is_file() or path.suffix.lower() not in suffixes or self._ignored(path):
                    continue
                try:
                    if path.stat().st_size > self.settings.max_file_bytes:
                        continue
                    content = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if not pattern.search(content):
                    continue
                for index, line in enumerate(content.splitlines(), start=1):
                    if pattern.search(line):
                        hits.append(
                            CodeHit(
                                path=path,
                                line=index,
                                text=line.strip()[:300],
                                is_definition=bool(_DEFINITION.search(line)),
                            )
                        )
                        if len(hits) >= self.settings.max_results:
                            return hits
        return hits

    # -- rendering ------------------------------------------------------- #

    def _render(self, hits: list[CodeHit]) -> str:
        # Definitions first: where a symbol is declared explains more than where
        # it is used, and there are always fewer of them.
        ordered = sorted(hits, key=lambda h: (not h.is_definition, str(h.path), h.line))
        lines = []
        current = ""
        for hit in ordered:
            display = self._display(hit.path)
            if display != current:
                lines.append(f"\n{display}")
                current = display
            marker = "def" if hit.is_definition else "   "
            lines.append(f"  {marker} {hit.line}: {hit.text}")
        return "\n".join(lines).strip()

    def _display(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root)).replace("\\", "/")
        except ValueError:
            return str(path).replace("\\", "/")
