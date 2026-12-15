"""Infrastructure-owned connections and supported-operation boundaries."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter
from typing import NoReturn
from uuid import uuid4

from psycopg import Error as PsycopgError
from psycopg.pq import TransactionStatus
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError, TimeoutError as PoolTimeoutError

from tabula_rasa.database_metrics import current_metrics

from .config import DatabaseSettings


def _before_query(conn, cursor, statement, parameters, context, executemany):
    metrics = current_metrics.get()
    if metrics is not None:
        metrics.queries += 1
        context.query_started = perf_counter()


def _finish_query(context):
    metrics = current_metrics.get()
    started = getattr(context, "query_started", None)
    if metrics is not None and started is not None:
        metrics.query_ms += (perf_counter() - started) * 1000


def _after_query(conn, cursor, statement, parameters, context, executemany):
    _finish_query(context)


def _query_error(error):
    _finish_query(error.execution_context)


class DatabaseError(RuntimeError):
    """Safe failure code; never retain SQL, parameters, or driver messages."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(f"PostgreSQL operation failed ({code}).")


def safe_database_error(error: SQLAlchemyError | PsycopgError) -> DatabaseError:
    state = getattr(getattr(error, "orig", error), "sqlstate", None)
    metrics = current_metrics.get()
    if metrics is not None:
        if isinstance(error, PoolTimeoutError):
            metrics.failure = "checkout_timeout"
        elif state == "53300":
            metrics.failure = "connection_limit"
    codes = {
        "23505": "duplicate", "23503": "reference", "23514": "invariant",
        "23502": "required", "40001": "concurrent_write", "40P01": "concurrent_write",
        "25006": "read_only",
        "55000": "backend_inactive",
        "TR423": "period_closed", "TR403": "forbidden", "TR409": "conflict",
        "53300": "database_exhausted",
    }
    return DatabaseError("database_exhausted" if isinstance(error, PoolTimeoutError) else codes.get(state, "unavailable"))


def raise_database_error(failure: DatabaseError) -> NoReturn:
    # contextlib throws the provider exception into the generator while its
    # caller is still handling it. Clear that implicit context before re-raise.
    try:
        raise failure from None
    except DatabaseError:
        failure.__context__ = None
        raise


@dataclass
class _Operation:
    connection: Connection
    read_only: bool
    failed: bool = False


class Database:
    """One pool. Repositories composed with this instance join its operation.

    Connections stay inside infrastructure adapters. Services still consume
    repository records. No mutation retries or post-success readbacks occur.
    """

    def __init__(self, settings: DatabaseSettings, *, statement_timeout_ms=None):
        if statement_timeout_ms is not None and (type(statement_timeout_ms) is not int or not 1 <= statement_timeout_ms <= 30000):
            raise ValueError('Invalid statement timeout.')
        connect_args = {"connect_timeout": settings.connect_timeout}
        if statement_timeout_ms is not None:
            connect_args['options'] = f'-c statement_timeout={statement_timeout_ms}'
        self.engine = create_engine(
            settings.url,
            pool_pre_ping=True,
            pool_timeout=3,
            pool_size=settings.pool_size,
            max_overflow=settings.max_overflow,
            echo=False,
            hide_parameters=True,
            connect_args=connect_args,
        )
        self.capacity = settings.pool_size + settings.max_overflow
        event.listen(self.engine, "before_cursor_execute", _before_query)
        event.listen(self.engine, "after_cursor_execute", _after_query)
        event.listen(self.engine, "handle_error", _query_error)
        self._operation: ContextVar[_Operation | None] = ContextVar(
            "tabula_postgres_operation", default=None,
        )
        from .audit import INTERNAL_AUDIT
        self._audit_context = ContextVar('tabula_postgres_audit_context', default=INTERNAL_AUDIT)

    @contextmanager
    def transaction(
        self, *, read_only: bool = False, require_outer: bool = False,
    ) -> Iterator[Connection]:
        current = self._operation.get()
        if current is not None:
            if require_outer or (current.read_only and not read_only):
                current.failed = True
                raise DatabaseError("boundary_mismatch")
            try:
                yield current.connection
            except BaseException:
                current.failed = True
                raise
            return
        try:
            with self._connect() as connection:
                if read_only:
                    connection = connection.execution_options(isolation_level="REPEATABLE READ")
                with connection.begin():
                    # UTC is for instants only; SQL date retains calendar meaning.
                    connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
                    if read_only:
                        connection.execute(text("SET TRANSACTION READ ONLY"))
                    else:
                        from .audit import configure_audit
                        configure_audit(connection, self._audit_context.get(), uuid4().hex)
                    operation = _Operation(connection, read_only)
                    token = self._operation.set(operation)
                    try:
                        yield connection
                        if (operation.failed or connection.connection.driver_connection.info.transaction_status
                                == TransactionStatus.INERROR):
                            raise DatabaseError("operation_aborted")
                    finally:
                        self._operation.reset(token)
        except (SQLAlchemyError, PsycopgError) as error:
            failure = safe_database_error(error)
        else:
            return
        # Suppressing display with `from None` still retains __context__. Drop
        # the provider exception entirely before exposing the safe failure.
        raise_database_error(failure)

    @contextmanager
    def _connect(self):
        metrics = current_metrics.get()
        if metrics is None:
            with self.engine.connect() as connection:
                yield connection
            return
        pool = self.engine.pool
        metrics.capacity = self.capacity
        metrics.checked_out = max(metrics.checked_out, pool.checkedout())
        start = perf_counter()
        try:
            connection = self.engine.connect()
        finally:
            acquired = perf_counter()
            metrics.acquire_ms += (acquired - start) * 1000
        try:
            with connection:
                metrics.checked_out = max(metrics.checked_out, pool.checkedout())
                yield connection
        finally:
            metrics.hold_ms += (perf_counter() - acquired) * 1000

    def dispose(self) -> None:
        """Release pooled resources on worker/test shutdown."""
        self.engine.dispose()

    def health(self) -> dict[str, object]:
        from .migrations import current_revision

        try:
            with self.transaction(read_only=True) as connection:
                connection.execute(text("SET LOCAL statement_timeout = 2000"))
                connection.execute(text("SELECT 1"))
                revision = current_revision(connection)
            return {"connected": True, "revision": revision}
        except DatabaseError as error:
            return {"connected": False, "code": error.code}
