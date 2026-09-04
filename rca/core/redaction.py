"""Secret and PII scrubbing.

Production logs and HTTP bodies are the richest evidence available and the most
dangerous thing to forward to a model. Everything collected passes through this
module before it reaches a prompt, a cache file, or a report.

The redactor is deliberately conservative and *stateful per run*: a given secret
always maps to the same placeholder, so the model can still reason about
"the same token appeared in both requests" without ever seeing the token.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

# Ordered: earlier patterns win, so a JWT is labelled as a JWT rather than as a
# generic long token.
BUILTIN_PATTERNS: list[tuple[str, str]] = [
    ("JWT", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    ("ANTHROPIC_KEY", r"\bsk-ant-[A-Za-z0-9_\-]{16,}\b"),
    ("OPENAI_KEY", r"\bsk-[A-Za-z0-9]{32,}\b"),
    ("AWS_ACCESS_KEY", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("AWS_SECRET", r"(?i)\baws_secret_access_key\s*[:=]\s*\S+"),
    ("GITHUB_TOKEN", r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    ("SLACK_TOKEN", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ("PRIVATE_KEY", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ("BEARER", r"(?i)\b(?:authorization|bearer)\s*[:=]?\s*(?:bearer\s+)?[A-Za-z0-9._\-]{20,}"),
    ("PASSWORD", r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|token)\s*[\"']?\s*[:=]\s*[\"']?([^\s\"',;}]{6,})"),
    ("EMAIL", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ("CARD", r"\b(?:\d[ -]?){13,19}\b"),
    ("IBAN", r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"),
]


@dataclass
class Redactor:
    """Replaces secrets with stable placeholders like ``<JWT:a91f>``."""

    enabled: bool = True
    extra_patterns: list[str] = field(default_factory=list)
    keep_last: int = 4

    _compiled: list[tuple[str, re.Pattern[str]]] = field(default_factory=list, init=False)
    _seen: dict[str, str] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self._compiled = [(label, re.compile(pat)) for label, pat in BUILTIN_PATTERNS]
        for i, pat in enumerate(self.extra_patterns):
            try:
                self._compiled.append((f"CUSTOM{i}", re.compile(pat)))
            except re.error:
                # A bad custom pattern must not take the run down; skip it.
                continue

    @property
    def hits(self) -> dict[str, str]:
        """placeholder -> label, for the report's "what was redacted" note."""
        return dict(self._seen)

    def _placeholder(self, label: str, value: str) -> str:
        digest = hashlib.sha1(value.encode("utf-8", "ignore")).hexdigest()[:4]
        tail = value[-self.keep_last :] if self.keep_last and len(value) > self.keep_last * 2 else ""
        token = f"<{label}:{digest}{('…' + tail) if tail else ''}>"
        self._seen[token] = label
        return token

    def scrub(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        out = text
        for label, pattern in self._compiled:
            def repl(match: re.Match[str], _label: str = label) -> str:
                # If the pattern captured the secret specifically, keep the
                # surrounding key name intact so the log line stays readable.
                if match.groups() and match.group(1):
                    secret = match.group(1)
                    return match.group(0).replace(secret, self._placeholder(_label, secret))
                return self._placeholder(_label, match.group(0))

            out = pattern.sub(repl, out)
        return out

    def scrub_obj(self, obj: object) -> object:
        """Scrub strings anywhere inside a nested dict/list structure."""
        if isinstance(obj, str):
            return self.scrub(obj)
        if isinstance(obj, dict):
            return {k: self.scrub_obj(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return type(obj)(self.scrub_obj(v) for v in obj)
        return obj


NULL_REDACTOR = Redactor(enabled=False)
