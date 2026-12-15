"""Exercise the application pool and the live HTTP probe together."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from time import monotonic, sleep

import pytest

from fastapi.testclient import TestClient
from sqlalchemy import text

from tabula_rasa.http.app import create_app
from tabula_rasa.http.composition import PostgresRuntime
from tabula_rasa.infrastructure.postgres.config import DatabaseSettings
from tabula_rasa.infrastructure.postgres.runtime import Database
from tests.http.test_observability import events
from tests.http.test_transport import SETTINGS


@contextmanager
def probe(settings):
    db = Database(settings)
    runtime = PostgresRuntime(db, None, service_factory=None)
    with TestClient(create_app(settings=SETTINGS, runtime_factory=lambda _: runtime)) as client:
        yield client, db


def test_capacity_and_recovery(database, caplog):
    caplog.set_level("INFO", logger="tabula_rasa.http")
    with probe(DatabaseSettings(database.engine.url, pool_size=1, max_overflow=0)) as (client, db):
        with db.engine.connect():
            start = monotonic()
            assert client.get("/health/ready").status_code == 503
            assert monotonic() - start < 5
            failure = events(caplog)[-1]
            assert failure["db_failure"] == "checkout_timeout"
            assert failure["db_checked_out"] == failure["db_capacity"] == 1
            assert failure["db_acquire_ms"] >= 2900
        assert client.get("/health/ready").status_code == 200
        healthy = events(caplog)[-1]
        assert healthy["db_queries"] >= 5
        assert healthy["db_hold_ms"] >= healthy["db_query_ms"] > 0
        assert db.engine.pool.checkedout() == 0


def test_wrong_head_and_refusal(database, caplog):
    caplog.set_level("INFO", logger="tabula_rasa.http")
    with probe(DatabaseSettings(database.engine.url)) as (client, db):
        with db.engine.begin() as conn:
            conn.execute(text("DELETE FROM alembic_version"))
        assert client.get("/health/ready").status_code == 503
        assert events(caplog)[-1]["db_failure"] == "schema_mismatch"
        assert db.engine.pool.checkedout() == 0
    with probe(DatabaseSettings(database.engine.url.set(host="127.0.0.1", port=1), connect_timeout=2)) as (client, db):
        start = monotonic()
        assert client.get("/health/ready").status_code == 503
        assert monotonic() - start < 5
        assert db.engine.pool.checkedout() == 0


@pytest.mark.parametrize("stage", ["connect", "schema"])
def test_slow_probe_has_one_worker_and_recovers(database, monkeypatch, caplog, stage):
    from tabula_rasa.infrastructure.postgres import migrations

    caplog.set_level("INFO", logger="tabula_rasa.http")
    entered, release = Event(), Event()
    monkeypatch.setattr("tabula_rasa.http.app.READINESS_TIMEOUT", 0.5)
    with probe(DatabaseSettings(database.engine.url)) as (client, db), ThreadPoolExecutor(1) as executor:
        owner, method = (migrations, "current_revision") if stage == "schema" else (db.engine, "connect")
        original = getattr(owner, method)

        def slow(*args):
            entered.set()
            release.wait(5)
            return original(*args)

        monkeypatch.setattr(owner, method, slow)
        pending = executor.submit(client.get, "/health/ready")
        try:
            assert entered.wait(2)
            assert client.get("/health/live").status_code == 200
            assert pending.result(timeout=2).status_code == 503
            assert events(caplog)[-1]["db_failure"] == "probe_timeout"
            for _ in range(4):
                assert client.get("/health/ready").status_code == 503
                assert events(caplog)[-1]["db_failure"] == "probe_busy"
            assert db.engine.pool.checkedout() == (1 if stage == "schema" else 0)
        finally:
            release.set()
        for _ in range(100):
            if client.get("/health/ready").status_code == 200:
                break
            sleep(0.02)
        else:
            raise AssertionError("probe did not recover")
        assert db.engine.pool.checkedout() == 0
