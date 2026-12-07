"""Provider-neutral entitlements composed with real business authority."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import text

from tabula_rasa.application.authorization import authorize_action
from tabula_rasa.application.billing_policy import SubscriptionTerms
from tabula_rasa.application.billing_reconciliation import VerifiedSubscriptionEvent
from tabula_rasa.application.identity import IdentityError
from tabula_rasa.infrastructure.postgres.billing_access import PostgresBillingAccess
from tabula_rasa.infrastructure.postgres.billing_accounts import PostgresBillingAccounts
from tabula_rasa.infrastructure.postgres.migrations import migration_config, upgrade, head_revision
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


def test_unlink_requires_current_payer_owner_or_admin_and_applies_standalone_free(database):
    identity, accounts, subscriptions, alice, bob, alpha, beta = _linked_account(database)
    admin = identity.resolve_user(verified("unlink-admin"))
    editor = identity.resolve_user(verified("unlink-editor"))
    later = identity.resolve_user(verified("unlink-late-accountant"))
    identity.set_membership(beta, admin.id, "admin")
    identity.set_membership(beta, editor.id, "editor")
    identity.set_membership(beta, later.id, "accountant")
    identity.set_membership(alpha, later.id, "accountant")
    link = accounts.current_link_id(admin.id, "payer-account", beta)
    access = PostgresBillingAccess(database)
    assert "bookkeeping:write" not in access.for_member(bob.id, beta, as_of=NOW).capabilities
    for actor, organization, link_id in ((editor, beta, link), (bob, alpha, link), (bob, beta, uuid4())):
        with pytest.raises(IdentityError, match="forbidden"):
            accounts.unlink(actor.id, "payer-account", organization, link_id)

    first = accounts.unlink(admin.id, "payer-account", beta, link)
    assert accounts.unlink(alice.id, "payer-account", beta, link) == first
    assert accounts.unlink(bob.id, "payer-account", beta, link) == first
    identity.set_membership(beta, admin.id, "editor")
    with pytest.raises(IdentityError, match="forbidden"):
        accounts.unlink(admin.id, "payer-account", beta, link)
    assert subscriptions.for_organization(beta) is None
    assert subscriptions.for_organization(alpha) is not None
    result = access.for_member(bob.id, beta, as_of=NOW)
    assert result.state == "free" and "bookkeeping:write" in result.capabilities
    assert not access.for_member(later.id, beta, as_of=NOW).capabilities
    assert "bookkeeping:write" in access.for_member(later.id, alpha, as_of=NOW).capabilities
    assert [item.organization_id for item in identity.allowed_entities(alice.id)] == [alpha]
    assert {item.organization_id for item in identity.allowed_entities(later.id)} == {alpha, beta}
    with database.transaction(read_only=True) as connection:
        assert connection.execute(text("""SELECT link_id, organization_id, unlinked_by, unlinked_at
            FROM billing_unlinks""")).all() == [(link, beta, admin.id, first.unlinked_at)]


def test_unlink_replay_and_retired_approval_cannot_change_a_later_link(database):
    _, accounts, _, alice, bob, alpha, beta = _linked_account(database)
    request = accounts.request_link(alice.id, "payer-account", beta)
    link = accounts.current_link_id(alice.id, "payer-account", beta)
    first = accounts.unlink(alice.id, "payer-account", beta, link)
    with pytest.raises(IdentityError, match="conflict"):
        accounts.approve_link(bob.id, beta, request)
    fresh = accounts.request_link(alice.id, "payer-account", beta)
    assert fresh != request
    accounts.approve_link(bob.id, beta, fresh)
    replacement = accounts.current_link_id(bob.id, "payer-account", beta)
    assert replacement != link
    assert accounts.unlink(alice.id, "payer-account", beta, link) == first
    assert accounts.current_link_id(bob.id, "payer-account", beta) == replacement
    assert not accounts.free_limits_for_organization(beta).editable

    primary = accounts.current_link_id(alice.id, "payer-account", alpha)
    accounts.unlink(alice.id, "payer-account", alpha, primary)
    assert accounts.free_limits_for_organization(beta).editable


def test_unlink_rollback_restores_current_coverage_and_link_approval(database):
    _, accounts, subscriptions, alice, bob, _, beta = _linked_account(database)
    request = accounts.request_link(alice.id, "payer-account", beta)
    link = accounts.current_link_id(bob.id, "payer-account", beta)
    with pytest.raises(RuntimeError, match="abort"):
        with database.transaction():
            accounts.unlink(bob.id, "payer-account", beta, link)
            raise RuntimeError("abort")

    assert accounts.current_link_id(bob.id, "payer-account", beta) == link
    assert accounts.request_link(alice.id, "payer-account", beta) == request
    assert subscriptions.for_organization(beta) is not None
    with database.transaction(read_only=True) as connection:
        assert connection.scalar(text("SELECT count(*) FROM billing_unlinks")) == 0


def test_relink_to_payer_without_subscription_keeps_free_limits(database):
    _, alice, bob, alpha, beta = setup(database)
    accounts = PostgresBillingAccounts(database)
    accounts.create_account(alice.id, "payer-account")
    accounts.approve_link(bob.id, beta, accounts.request_link(alice.id, "payer-account", beta))
    accounts.unlink(alice.id, "payer-account", beta, accounts.current_link_id(alice.id, "payer-account", beta))

    accounts.create_account(bob.id, "other-payer")
    access = PostgresBillingAccess(database)
    assert access.for_member(alice.id, alpha, as_of=NOW).state == "no_subscription"
    accounts.approve_link(alice.id, alpha, accounts.request_link(bob.id, "other-payer", alpha))
    assert access.for_member(alice.id, alpha, as_of=NOW).state == "free"
    accounts.approve_link(bob.id, beta, accounts.request_link(bob.id, "other-payer", beta))

    first = access.for_member(alice.id, alpha, as_of=NOW)
    second = access.for_member(bob.id, beta, as_of=NOW)
    assert first.state == second.state == "free"
    assert "bookkeeping:write" in first.capabilities
    assert second.capabilities == {"bookkeeping:read", "bookkeeping:export"}


def test_unlink_migration_preserves_links_prior_request_and_subscription(empty_database):
    with empty_database.engine.begin() as connection:
        command.upgrade(migration_config(connection), "0030_billing_unlink_requests")
    _, alice, bob, alpha, beta = setup(empty_database)
    with empty_database.transaction() as connection:
        connection.execute(text("""INSERT INTO billing_plan_versions (plan_key, version, entitlements)
            VALUES ('free-plan', 1, '{}')"""))
    subscriptions = _initialize(empty_database, alice.id, "payer-account", "synthetic-subscription")
    accounts = PostgresBillingAccounts(empty_database)
    original = subscriptions.for_payer(alice.id, "payer-account")
    with empty_database.transaction() as connection:
        connection.execute(text("""INSERT INTO billing_account_links (organization_id, billing_account_id)
            VALUES (:alpha, 'payer-account'), (:beta, 'payer-account')"""), {"alpha": alpha, "beta": beta})
        connection.execute(text("""UPDATE billing_account_links SET unlink_requested_by=:actor,
            unlink_requested_at=clock_timestamp() WHERE organization_id=:beta"""), {"actor": bob.id, "beta": beta})
        links = connection.execute(text("""SELECT organization_id, linked_at, unlink_requested_by, unlink_requested_at
            FROM billing_account_links ORDER BY organization_id""")).all()
    upgrade(empty_database)
    assert empty_database.health()["revision"] == head_revision()
    with empty_database.transaction(read_only=True) as connection:
        upgraded = connection.execute(text("""SELECT organization_id, linked_at, unlink_requested_by, unlink_requested_at
            FROM billing_account_links ORDER BY organization_id""")).all()
        assert connection.scalar(text("SELECT count(*) FROM billing_unlinks")) == 0
    assert upgraded == links
    assert subscriptions.for_payer(alice.id, "payer-account") == original
    alpha_id = accounts.current_link_id(alice.id, "payer-account", alpha)
    beta_id = accounts.current_link_id(bob.id, "payer-account", beta)
    assert alpha_id != beta_id
    assert accounts.unlink(bob.id, "payer-account", beta, beta_id).unlinked_at is not None
