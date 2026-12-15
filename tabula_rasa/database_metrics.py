"""Request-local counters shared with synchronous database workers."""

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class DatabaseMetrics:
    acquire_ms: float = 0
    hold_ms: float = 0
    query_ms: float = 0
    queries: int = 0
    checked_out: int = 0
    capacity: int = 0
    failure: str | None = None


current_metrics: ContextVar[DatabaseMetrics | None] = ContextVar("database_metrics", default=None)
