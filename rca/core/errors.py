"""Exception hierarchy.

Every failure mode the system can hit is named, so the CLI and the HTTP API can
turn it into an actionable message instead of a stack trace.
"""

from __future__ import annotations


class RCAError(Exception):
    """Base class for every error raised by RCA Copilot."""

    #: Shown to the user underneath the message. Override in subclasses.
    hint: str = ""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if hint is not None:
            self.hint = hint


class ConfigError(RCAError):
    hint = "Check config/rca.yaml and your .env file."


class IngestError(RCAError):
    hint = "Run `rca formats` to see the failure formats that are supported."


class ProviderError(RCAError):
    """The language model backend could not be reached or refused the request."""

    hint = "Run `rca doctor` to check which model backends are reachable."


class BudgetExceeded(RCAError):
    """A run hit its token / cost / wall-clock ceiling."""

    hint = "Raise the ceiling with --budget-usd, or narrow the run with --only."


class ConnectorError(RCAError):
    """A data source connector failed.

    Connector failures are *non-fatal* by design: an investigation degrades to the
    sources that did answer, and the missing source is recorded in the report so
    the reader knows the analysis had a blind spot.
    """

    def __init__(self, source: str, message: str, hint: str | None = None) -> None:
        super().__init__(f"[{source}] {message}", hint)
        self.source = source


class ConnectorUnavailable(ConnectorError):
    """The connector is not configured — distinct from configured-but-broken."""

    hint = "This source is optional. Configure it in config/rca.yaml to enable it."
