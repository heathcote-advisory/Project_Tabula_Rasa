"""Synthetic native PostgreSQL gate, fixture and two-entity deployment isolation."""

from fastapi.testclient import TestClient
import pytest

from tabula_rasa.deployment import database as tooling
from tabula_rasa.http.alpha import password_hash
from tabula_rasa.http.app import create_app
from tabula_rasa.http.config import HttpSettings
from tabula_rasa.infrastructure.postgres.composition import create_postgres_services
from tabula_rasa.infrastructure.postgres.config import DatabaseSettings
from tabula_rasa.infrastructure.postgres.reference_data import PostgresLedgerSetupRepository
from tabula_rasa.infrastructure.postgres.runtime import Database


def test_hosted_gate_native_fixture_isolation_and_repeat_seed_refusal(database, monkeypatch):
    # Only the provider endpoint boundary is substituted, with a disposable native DB.
    monkeypatch.setattr(tooling, "bound_database", lambda _: database)
    tooling.seed({})
    with pytest.raises(Exception):
        tooling.seed({})
    PostgresLedgerSetupRepository.create_entity(database, "other-synthetic", "Other fixture")
    other = create_postgres_services(database, "other-synthetic")
    other.accounts.create("Other environment only", "Bank", "99.00")
    monkeypatch.setattr("tabula_rasa.http.composition.open_alpha_database",
                        lambda _: Database(DatabaseSettings(database.engine.url)))
    configured = HttpSettings("staging", "https://stage.example.test", "test-release", "alpha-synthetic",
                              "stage", password_hash("synthetic-only"))
    with TestClient(create_app(settings=configured), base_url=configured.public_origin) as client:
        assert client.get("/health/ready").status_code == 200
        assert client.get("/api/v1/session").status_code == 401
        client.auth = ("stage", "synthetic-only")
        assert client.get("/api/v1/session").json()["entity"]["id"] == "alpha-synthetic"
        rows = client.get("/api/v1/entities/alpha-synthetic/accounts").json()["items"]
        assert len(rows) == 1 and rows[0]["name"] == "Deployment connectivity"
        assert rows[0]["opening_balance"] == "0.00"
        assert client.get("/api/v1/entities/other-synthetic/accounts").status_code == 403
        # The hosted gate preserves CSRF and loaded-baseline validation.
        session = client.get("/api/v1/session").json()
        headers = {"Origin": configured.public_origin, "X-CSRF-Token": session["csrf_token"]}
        path = "/api/v1/entities/alpha-synthetic/accounts/" + rows[0]["id"]
        changes = {key: rows[0][key] for key in ("type", "classification", "opening_balance", "active", "parent_id")}
        changes["name"] = "Revised synthetic account"
        missing = client.patch(path, headers=headers, json={"changes": changes})
        assert missing.status_code == 422 and missing.json()["error"]["code"] == "baseline_required"
        payload = {"baseline": rows[0]["baseline"], "changes": changes}
        assert client.patch(path, json=payload).status_code == 403
        saved = client.patch(path, headers=headers, json=payload)
        assert saved.status_code == 200 and saved.json()["baseline"] != rows[0]["baseline"]
        stale = client.patch(path, headers=headers, json=payload)
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale"
        assert other.accounts.list()[0]["name"] == "Other environment only"


def test_migration_runs_existing_cli_against_native_current_head(database, monkeypatch):
    monkeypatch.setattr(tooling, "bound_database", lambda _: database)
    from os import environ
    tooling.migrate({**environ, "TABULA_RASA_DATABASE_URL": database.engine.url.render_as_string(hide_password=False)})
    assert database.health()["connected"] is True


def test_operator_bootstrap_requires_blank_native_database(empty_database, monkeypatch):
    from os import environ
    from sqlalchemy import text
    monkeypatch.setattr(tooling, "bound_database", lambda _: empty_database)
    configured = {**environ, "TABULA_RASA_DATABASE_URL": empty_database.engine.url.render_as_string(hide_password=False)}
    with empty_database.transaction() as connection:
        connection.execute(text("CREATE TABLE retained_record (id integer)"))
    with pytest.raises(ValueError, match="blank database"):
        tooling.migrate(configured, bootstrap=True)
    with empty_database.transaction() as connection:
        connection.execute(text("DROP TABLE retained_record"))
    tooling.migrate(configured, bootstrap=True)
    assert empty_database.health()["revision"] == tooling.head_revision()


def test_production_gate_runs_on_native_current_head_and_rejects_a_pending_revision(database, monkeypatch):
    from sqlalchemy import text
    from tabula_rasa.infrastructure.postgres.migrations import current_revision

    monkeypatch.setattr(tooling, "open_bound_neon_database", lambda _: database)
    configured = {"TABULA_RASA_ENVIRONMENT": "production"}
    tooling.migrate(configured)
    with database.engine.begin() as connection:
        assert current_revision(connection) == tooling.head_revision()
        # Change only the disposable fixture's marker. The deployment gate
        # must refuse to run Alembic from this older head.
        connection.execute(text("UPDATE public.alembic_version SET version_num = '0014_document_locations'"))
    with pytest.raises(ValueError, match="current image schema head"):
        tooling.migrate(configured)
    with database.engine.connect() as connection:
        assert current_revision(connection) == "0014_document_locations"


def test_bound_maintenance_migrates_real_source_once_and_checks_runtime_role(empty_database, monkeypatch):
    from uuid import uuid4

    from alembic import command

    from tabula_rasa.deployment import schema_migration
    from tabula_rasa.infrastructure.postgres.migrations import migration_config

    runtime = "window_" + uuid4().hex
    source, target = "0020_book_currency", "0021_customer_lifecycle"
    with empty_database.engine.begin() as connection:
        command.upgrade(migration_config(connection), source)
        connection.exec_driver_sql(f'CREATE ROLE "{runtime}" NOLOGIN')
        connection.exec_driver_sql(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO "{runtime}"')
        connection.exec_driver_sql(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO "{runtime}"')
        migration_role = connection.exec_driver_sql("SELECT current_user").scalar_one()
    # Simulate the historical image whose packaged head is the target.
    upgrade = command.upgrade
    monkeypatch.setattr(command, "upgrade", lambda config, revision: upgrade(
        config, target if revision == "head" else revision))
    monkeypatch.setattr(schema_migration, "head_revision", lambda: target)
    monkeypatch.setattr(schema_migration, "open_bound_neon_database", lambda _: empty_database)
    environ = {
        "TABULA_RASA_ENVIRONMENT": "staging", "TABULA_RASA_RELEASE_ID": "a" * 40, "WINDOW_RELEASE": "a" * 40,
        "WINDOW_SOURCE_SCHEMA": source, "WINDOW_TARGET_SCHEMA": target, "WINDOW_RUNTIME_ROLE": runtime,
    }
    try:
        with pytest.raises(ValueError, match="separate migration owner"):
            schema_migration.execute({**environ, "WINDOW_RUNTIME_ROLE": migration_role}, apply=True)
        schema_migration.execute(environ, apply=False)
        assert empty_database.health()["revision"] == source
        schema_migration.execute(environ, apply=True)
        assert empty_database.health()["revision"] == target
        with pytest.raises(ValueError, match="approved source revision"):
            schema_migration.execute(environ, apply=True)
    finally:
        with empty_database.engine.begin() as connection:
            connection.exec_driver_sql(f'DROP OWNED BY "{runtime}"')
            connection.exec_driver_sql(f'DROP ROLE "{runtime}"')


@pytest.mark.parametrize("failure", [None, "missing_grant", "lock"])
def test_bound_multi_revision_rollout_uses_the_same_contract(empty_database, tmp_path, monkeypatch, failure):
    from shutil import copytree
    from uuid import uuid4

    from alembic import command

    from tabula_rasa.deployment import schema_migration
    from tabula_rasa.infrastructure.postgres import migrations

    source, target = "0021_customer_lifecycle", "0036_future"
    root = tmp_path / "migrations"
    copytree(migrations.MIGRATION_ROOT, root)
    (root / "versions/0036_future.py").write_text(
        """from alembic import op
revision = "0036_future"
down_revision = "0035_sibling_names"
rollout = {
    "mode": "maintenance",
    "data": "Adds a nullable note without backfill.",
    "recovery": "forward_only",
    "grants": (("column", "external_connections.future_note", ("SELECT",)),),
}
def upgrade():
    op.execute("ALTER TABLE external_connections ADD COLUMN future_note text")
""", encoding="utf-8",
    )
    monkeypatch.setattr(migrations, "MIGRATION_ROOT", root)
    monkeypatch.setattr(schema_migration, "open_bound_neon_database", lambda _: empty_database)
    assert [step.revision for step in schema_migration.rollout_path(source, target)] == [
        "0022_drive_recovery_binding", "0023_business_currency", "0024_mileage_vehicles", "0025_enrollment_drive_setup", "0026_customer_policies",
        "0027_billing_storage", "0028_billing_account_links", "0029_account_subscriptions",
        "0030_billing_unlink_requests", "0031_billing_unlinks", "0032_journal_parity", "0033_annual_depreciation", "0034_zero_journals", "0035_sibling_names", target,
    ]
    assert [step.revision for step in schema_migration.rollout_path("0035_sibling_names", target)] == [target]
    runtime = "window_" + uuid4().hex
    with empty_database.engine.begin() as connection:
        command.upgrade(migrations.migration_config(connection), source)
        connection.exec_driver_sql(f'CREATE ROLE "{runtime}" NOLOGIN')
        if failure != "missing_grant":
            connection.exec_driver_sql(f'GRANT SELECT, INSERT, UPDATE ON external_connections TO "{runtime}"')
            connection.exec_driver_sql(f'GRANT SELECT, INSERT, UPDATE ON mileage_records,business_entities TO "{runtime}"')
            connection.exec_driver_sql(f'GRANT SELECT, UPDATE ON beta_program,drive_oauth_requests TO "{runtime}"')
            connection.exec_driver_sql(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{runtime}"')
    environ = {
        "TABULA_RASA_ENVIRONMENT": "staging", "TABULA_RASA_RELEASE_ID": "a" * 40, "WINDOW_RELEASE": "a" * 40,
        "WINDOW_SOURCE_SCHEMA": source, "WINDOW_TARGET_SCHEMA": target, "WINDOW_RUNTIME_ROLE": runtime,
    }
    try:
        schema_migration.execute(environ, apply=False)
        if failure == "missing_grant":
            with pytest.raises(schema_migration.ContractError, match="runtime grants"):
                schema_migration.execute(environ, apply=True)
        elif failure == "lock":
            from tabula_rasa.infrastructure.postgres.runtime import DatabaseError

            with empty_database.engine.begin() as competing:
                competing.exec_driver_sql("SELECT pg_advisory_xact_lock(244, 1)")
                with pytest.raises(DatabaseError):
                    schema_migration.execute(environ, apply=True)
        else:
            schema_migration.execute(environ, apply=True)
        assert empty_database.health()["revision"] == (source if failure else target)
        with empty_database.engine.connect() as connection:
            columns = connection.exec_driver_sql("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'external_connections' AND column_name IN ('drive_recovery_binding', 'future_note')
            """).scalars().all()
        assert set(columns) == (set() if failure else {"drive_recovery_binding", "future_note"})
    finally:
        with empty_database.engine.begin() as connection:
            connection.exec_driver_sql(f'DROP OWNED BY "{runtime}"')
            connection.exec_driver_sql(f'DROP ROLE "{runtime}"')
