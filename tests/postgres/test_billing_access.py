"""Provider-neutral entitlements composed with real business authority."""

from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import text

from tabula_rasa.application.authorization import authorize_action
from tabula_rasa.application.billing_policy import SubscriptionTerms
from tabula_rasa.application.billing_reconciliation import VerifiedSubscriptionEvent
from tabula_rasa.application.identity import IdentityError
from tabula_rasa.infrastructure.postgres.billing_access import PostgresBillingAccess
from tabula_rasa.infrastructure.postgres.billing_accounts import PostgresBillingAccounts
from tabula_rasa.infrastructure.postgres.migrations import migration_config, upgrade
from tests.postgres.test_billing_subscriptions import _initialize
from tests.postgres.test_identity import setup, verified


NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _linked_account(database):
    identity, alice, bob, alpha, beta = setup(database)
    with database.transaction() as connection:
        connection.execute(text("""INSERT INTO billing_plan_versions (plan_key, version, entitlements)
            VALUES ('free-plan', 1, '{}')"""))
    subscriptions = _initialize(database, alice.id, "payer-account", "synthetic-subscription")
    accounts = PostgresBillingAccounts(database)
    accounts.approve_link(alice.id, alpha, accounts.request_link(alice.id, "payer-account", alpha))
    accounts.approve_link(bob.id, beta, accounts.request_link(alice.id, "payer-account", beta))
    return identity, accounts, subscriptions, alice, bob, alpha, beta


def test_billing_limits_narrow_only_the_selected_business_permissions(database):
    identity, _, _, alice, bob, alpha, beta = _linked_account(database)
    access = PostgresBillingAccess(database)
    with pytest.raises(IdentityError, match="forbidden"):
        access.for_member(alice.id, beta, as_of=NOW)
    assert "bookkeeping:write" in access.for_member(alice.id, alpha, as_of=NOW).capabilities

    identity.set_membership(beta, alice.id, "read_only")
    identity.set_membership(beta, identity.resolve_user(verified("editor")).id, "editor")
    excluded = identity.resolve_user(verified("later-user"))
    identity.set_membership(beta, excluded.id, "accountant")
    identity.set_membership(alpha, excluded.id, "accountant")

    decision = access.for_member(bob.id, beta, as_of=NOW)
    assert decision.state == "free"
    authorize_action(decision.capabilities, "read")
    authorize_action(decision.capabilities, "export")
    for operation in ("write", "period_close", "entity_manage", "members_manage"):
        with pytest.raises(IdentityError, match="forbidden"):
            authorize_action(decision.capabilities, operation)
    assert access.for_member(alice.id, beta, as_of=NOW).capabilities == {"bookkeeping:read"}
    assert not access.for_member(excluded.id, beta, as_of=NOW).capabilities
    assert "bookkeeping:write" in access.for_member(excluded.id, alpha, as_of=NOW).capabilities


@pytest.mark.parametrize("state", ["paid", "trial", "ending", "grace"])
def test_known_and_unconfirmed_deadlines_preserve_existing_export_rights(database, state):
    _, _, subscriptions, alice, bob, alpha, beta = _linked_account(database)

    first_failure = NOW - timedelta(days=15) if state == "grace" else None
    subscriptions.apply_verified_event(
        "payer-account", VerifiedSubscriptionEvent("synthetic", "test", "term", "synthetic-subscription"),
        expected_version=1, plan_key="free-plan", plan_version=1,
        terms=SubscriptionTerms(state, NOW, first_failure),
    )
    access = PostgresBillingAccess(database)
    assert "bookkeeping:write" in access.for_member(bob.id, beta, as_of=NOW - timedelta(microseconds=1)).capabilities

    for actor, org in ((alice, alpha), (bob, beta)):
        result = access.for_member(actor.id, org, as_of=NOW)
        assert result.state == ("unconfirmed" if state == "paid" else "free")
        assert "bookkeeping:read" in result.capabilities
        assert "bookkeeping:export" in result.capabilities
        assert ("bookkeeping:write" in result.capabilities) is (state != "paid" and org == alpha)

    subscriptions.apply_verified_event(
        "payer-account", VerifiedSubscriptionEvent("synthetic", "test", "renewed", "synthetic-subscription"),
        expected_version=2, plan_key="free-plan", plan_version=1,
        terms=SubscriptionTerms("paid", NOW + timedelta(days=30)),
    )
    assert "bookkeeping:write" in access.for_member(bob.id, beta, as_of=NOW).capabilities


def test_unlink_request_requires_current_payer_owner_or_admin_and_leaves_links_in_place(database):
    identity, accounts, _, alice, bob, alpha, beta = _linked_account(database)
    admin = identity.resolve_user(verified("unlink-admin"))
    identity.set_membership(alpha, admin.id, "admin")
    assert accounts.pending_unlink(admin.id, "payer-account", alpha) is None
    with pytest.raises(IdentityError, match="forbidden"):
        accounts.request_unlink(bob.id, "payer-account", alpha)
    with pytest.raises(IdentityError, match="forbidden"):
        accounts.pending_unlink(bob.id, "payer-account", alpha)
    identity.set_membership(alpha, admin.id, "editor")
    with pytest.raises(IdentityError, match="forbidden"):
        accounts.request_unlink(admin.id, "payer-account", alpha)
    identity.set_membership(alpha, admin.id, "admin")
    alpha_request = accounts.request_unlink(admin.id, "payer-account", alpha)
    beta_request = accounts.request_unlink(alice.id, "payer-account", beta)
    assert accounts.pending_unlink(bob.id, "payer-account", beta) == beta_request
    assert accounts.pending_unlink(alice.id, "payer-account", alpha) == alpha_request
    assert accounts.request_unlink(bob.id, "payer-account", beta) == beta_request
    assert accounts.request_unlink(alice.id, "payer-account", alpha) == alpha_request
    identity.set_membership(alpha, admin.id, "editor")
    with pytest.raises(IdentityError, match="forbidden"):
        accounts.pending_unlink(admin.id, "payer-account", alpha)
    assert [item.organization_id for item in identity.allowed_entities(alice.id)] == [alpha]
    with database.transaction(read_only=True) as connection:
        rows = connection.execute(text("""SELECT organization_id, unlink_requested_by
            FROM billing_account_links WHERE billing_account_id='payer-account'""")).all()
        assert set(rows) == {(alpha, admin.id), (beta, alice.id)}
    assert accounts.free_limits_for_organization(alpha).editable
    assert not accounts.free_limits_for_organization(beta).editable


def test_unlink_migration_preserves_existing_links_and_subscription(empty_database):
    with empty_database.engine.begin() as connection:
        command.upgrade(migration_config(connection), "0029_account_subscriptions")
    _, accounts, subscriptions, alice, bob, alpha, beta = _linked_account(empty_database)
    original = subscriptions.for_payer(alice.id, "payer-account")
    with empty_database.transaction(read_only=True) as connection:
        links = connection.execute(text("""SELECT organization_id, linked_at FROM billing_account_links
            WHERE billing_account_id='payer-account' ORDER BY linked_at, organization_id""")).all()
    upgrade(empty_database)
    assert empty_database.health()["revision"] == "0030_billing_unlink_requests"
    with empty_database.transaction(read_only=True) as connection:
        upgraded = connection.execute(text("""SELECT organization_id, linked_at, unlink_requested_by, unlink_requested_at
            FROM billing_account_links WHERE billing_account_id='payer-account'
            ORDER BY linked_at, organization_id""")).all()
    assert upgraded == [(org, instant, None, None) for org, instant in links]
    assert subscriptions.for_payer(alice.id, "payer-account") == original
    assert accounts.free_limits_for_organization(alpha).editable
    assert accounts.request_unlink(bob.id, "payer-account", beta).requested_at is not None
