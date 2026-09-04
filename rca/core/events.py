"""Progress events.

The pipeline never prints. It emits events, and a listener decides how to render
them — Rich progress bars in the terminal, server-sent events in the web
console, plain lines in CI. That separation is what lets the same engine drive
three very different front ends, and it is why the terminal can stay honest
about what the system is doing at every moment instead of freezing on a spinner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable


class Stage(str, Enum):
    INGEST = "ingest"
    CLUSTER = "cluster"
    TRIAGE = "triage"
    PLAN = "plan"
    GATHER = "gather"
    INVESTIGATE = "investigate"
    VERDICT = "verdict"
    REPORT = "report"


class Level(str, Enum):
    DEBUG = "debug"
    INFO = "info"
    WARN = "warn"
    ERROR = "error"
    SUCCESS = "success"


@dataclass
class Event:
    stage: Stage
    message: str
    level: Level = Level.INFO
    detail: dict[str, Any] = field(default_factory=dict)
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


Listener = Callable[[Event], None]


class EventBus:
    """Synchronous fan-out. Deliberately tiny — no threads, no queues."""

    def __init__(self) -> None:
        self._listeners: list[Listener] = []
        self.history: list[Event] = []

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def emit(
        self,
        stage: Stage,
        message: str,
        level: Level = Level.INFO,
        **detail: Any,
    ) -> None:
        event = Event(stage=stage, message=message, level=level, detail=detail)
        self.history.append(event)
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                # A broken renderer must never abort an investigation.
                pass

    # Convenience wrappers ------------------------------------------------- #
    def info(self, stage: Stage, message: str, **detail: Any) -> None:
        self.emit(stage, message, Level.INFO, **detail)

    def warn(self, stage: Stage, message: str, **detail: Any) -> None:
        self.emit(stage, message, Level.WARN, **detail)

    def error(self, stage: Stage, message: str, **detail: Any) -> None:
        self.emit(stage, message, Level.ERROR, **detail)

    def success(self, stage: Stage, message: str, **detail: Any) -> None:
        self.emit(stage, message, Level.SUCCESS, **detail)
