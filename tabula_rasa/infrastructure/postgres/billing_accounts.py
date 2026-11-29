"""Private payer accounts, billing link requests, and free-plan projections."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text

from tabula_rasa.application.billing_policy import BillingMember, FreeBusinessLimits, LinkedBusiness, free_plan_limits
from tabula_rasa.application.identity import IdentityError
from .control_plane import ENTITY_ACCESS_SQL, identity_operation, lock_active_users


def lock_payer_account(connection, account_id, payer_id):
    if not connection.scalar(text("""SELECT id FROM billing_accounts
        WHERE id=:account AND payer_user_id=:payer FOR UPDATE"""), {"account": account_id, "payer": payer_id}):
        raise IdentityError("forbidden")


def _business_link_access(connection, actor_id, organization_id, *, lock=False):
    params = {"user": actor_id, "org": organization_id}
    if lock:
        _lock_organization(connection, params)
    access = connection.execute(text(ENTITY_ACCESS_SQL + " AND e.organization_id=:org"), params).mappings().one_or_none()
    if access is None or access["role"] not in {"owner", "admin"}:
        raise IdentityError("forbidden")
    return access


def _lock_organization(connection, params):
    if not connection.scalar(text("SELECT id FROM organizations WHERE id=:org FOR UPDATE"), params):
        raise IdentityError("forbidden")


def _require_unlink_access(connection, params, *, lock=False):
    if lock:
        lock_active_users(connection, params["actor"])
    query = """SELECT a.payer_user_id FROM billing_accounts a
        JOIN identity_users u ON u.id=:actor AND u.state='active'
        WHERE a.id=:account"""
    payer = connection.scalar(text(query + (" FOR UPDATE OF a" if lock else "")), params)
    if payer is None:
        raise IdentityError("forbidden")
    if lock:
        _lock_organization(connection, params)
    if payer != params["actor"]:
        _business_link_access(connection, params["actor"], params["org"])


@dataclass(frozen=True)
class BillingUnlink:
    unlinked_at: datetime


class PostgresBillingAccounts:
    """Read dormant billing data using an authorized internal connection.

    The caller establishes authority over the selected organization before
    invoking this repository. Other businesses supply link order only.
    """

    def __init__(self, database):
        self.database = database

    def create_account(self, payer_id: str, account_id: str) -> None:
        """Use an account ID assigned by the trusted caller before retry."""
        with identity_operation(self.database) as connection:
            lock_active_users(connection, payer_id)
            connection.execute(text("""INSERT INTO billing_accounts (id, payer_user_id)
                VALUES (:account, :payer) ON CONFLICT (id) DO NOTHING"""),
                {"account": account_id, "payer": payer_id})
            lock_payer_account(connection, account_id, payer_id)

    def request_link(self, payer_id: str, account_id: str, organization_id: str) -> str:
        """Request a link without changing business authority or charging."""
        with identity_operation(self.database) as connection:
            lock_active_users(connection, payer_id)
            lock_payer_account(connection, account_id, payer_id)
            params = {"account": account_id, "org": organization_id, "payer": payer_id, "id": uuid4().hex}
            request_id = connection.scalar(text("""INSERT INTO billing_link_requests
                (id, billing_account_id, organization_id, requested_by) VALUES (:id, :account, :org, :payer)
                ON CONFLICT (billing_account_id, organization_id) WHERE retired_at IS NULL
                DO NOTHING RETURNING id"""), params)
            if request_id is None:
                request_id = connection.scalar(text("""SELECT id FROM billing_link_requests
                    WHERE billing_account_id=:account AND organization_id=:org
                        AND requested_by=:payer AND retired_at IS NULL"""), params)
                if request_id is None:
                    raise IdentityError("conflict")
            return request_id

    def approve_link(self, approver_id: str, organization_id: str, request_id: str) -> None:
        """Approve the payer's exact request using current business authority."""
        with identity_operation(self.database) as connection:
            params = {"id": request_id, "org": organization_id, "user": approver_id}
            request = connection.execute(text("""SELECT billing_account_id, requested_by
                FROM billing_link_requests WHERE id=:id AND organization_id=:org"""), params).mappings().first()
            if request is None:
                raise IdentityError("forbidden")
            payer = request["requested_by"]
            account = request["billing_account_id"]
            lock_active_users(connection, approver_id, payer)
            lock_payer_account(connection, account, payer)
            access = _business_link_access(connection, approver_id, organization_id, lock=True)
            if access["closure_expires_at"] is not None:
                raise IdentityError("forbidden")
            if not connection.scalar(text("""SELECT 1 FROM billing_link_requests
                WHERE id=:id AND retired_at IS NULL"""), params):
                raise IdentityError("conflict")
            params["account"] = account
            linked = connection.scalar(text("""INSERT INTO billing_account_links (organization_id, billing_account_id)
                VALUES (:org, :account) ON CONFLICT (organization_id) DO NOTHING RETURNING billing_account_id"""), params)
            if linked is None:
                linked = connection.scalar(text("""SELECT billing_account_id FROM billing_account_links
                    WHERE organization_id=:org"""), params)
                if linked != account:
                    raise IdentityError("conflict")
            connection.execute(text("""UPDATE billing_link_requests SET approved_by=:user, approved_at=clock_timestamp()
                WHERE id=:id AND approved_at IS NULL"""), params)

    def current_link_id(self, actor_id: str, account_id: str, organization_id: str) -> UUID:
        """Read the identity of the exact link the actor can unlink."""
        params = {"account": account_id, "org": organization_id, "actor": actor_id}
        with identity_operation(self.database, read_only=True) as connection:
            _require_unlink_access(connection, params)
            link_id = connection.scalar(text("""SELECT id FROM billing_account_links
                WHERE organization_id=:org AND billing_account_id=:account"""), params)
            if link_id is None:
                raise IdentityError("forbidden")
            return link_id

    def unlink(self, actor_id: str, account_id: str, organization_id: str, link_id: UUID) -> BillingUnlink:
        """End coverage for the exact link and retain a receipt for safe retries."""
        params = {"account": account_id, "org": organization_id, "actor": actor_id, "link": link_id}
        with identity_operation(self.database) as connection:
            _require_unlink_access(connection, params, lock=True)
            unlinked_at = connection.scalar(text("""
                WITH removed AS (
                    DELETE FROM billing_account_links
                    WHERE organization_id=:org AND billing_account_id=:account AND id=:link
                    RETURNING id, organization_id, billing_account_id
                )
                INSERT INTO billing_unlinks (link_id, organization_id, billing_account_id, unlinked_by)
                SELECT id, organization_id, billing_account_id, :actor FROM removed
                RETURNING unlinked_at
            """), params)
            if unlinked_at is None:
                unlinked_at = connection.scalar(text("""SELECT unlinked_at FROM billing_unlinks
                    WHERE organization_id=:org AND billing_account_id=:account AND link_id=:link"""), params)
                if unlinked_at is None:
                    raise IdentityError("forbidden")
            else:
                connection.execute(text("""UPDATE billing_link_requests SET retired_at=:unlinked_at
                    WHERE billing_account_id=:account AND organization_id=:org AND retired_at IS NULL"""),
                    {**params, "unlinked_at": unlinked_at})
            return BillingUnlink(unlinked_at)

    def free_limits_for_organization(
        self, organization_id: str, *, require_unlink_history: bool = False,
    ) -> FreeBusinessLimits | None:
        """Project free limits from current links or a completed unlink."""
        with self.database.transaction(read_only=True) as connection:
            links = tuple(LinkedBusiness(**row) for row in connection.execute(text("""
                WITH last_unlink AS (
                    SELECT organization_id, max(unlinked_at) AS unlinked_at
                    FROM billing_unlinks WHERE organization_id = :org
                    GROUP BY organization_id
                )
                SELECT link.organization_id, link.linked_at
                FROM billing_account_links selected
                JOIN billing_account_links link ON link.billing_account_id = selected.billing_account_id
                WHERE selected.organization_id = :org
                    AND (NOT :require_unlink_history OR EXISTS (SELECT 1 FROM last_unlink))
                UNION ALL
                SELECT detached.organization_id, detached.unlinked_at
                FROM last_unlink detached
                WHERE NOT EXISTS (
                    SELECT 1 FROM billing_account_links active WHERE active.organization_id = :org
                )
            """), {"org": organization_id, "require_unlink_history": require_unlink_history}).mappings())
            if not links:
                return None

            members = connection.execute(text("""
                SELECT m.user_id, m.role, m.joined_at
                FROM memberships m
                JOIN identity_users u ON u.id = m.user_id AND u.state = 'active'
                WHERE m.organization_id = :organization_id AND m.state = 'active'
            """), {"organization_id": organization_id}).mappings().all()
            return free_plan_limits(
                links, organization_id=organization_id, active_members=tuple(BillingMember(**row) for row in members),
            )
