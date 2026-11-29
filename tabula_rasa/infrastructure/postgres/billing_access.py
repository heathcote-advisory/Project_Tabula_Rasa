"""Evaluate billing limits against current business permissions."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import text

from tabula_rasa.application.billing_policy import SubscriptionState
from tabula_rasa.application.identity import EntityAccess, IdentityError, access_capabilities
from .billing_accounts import PostgresBillingAccounts
from .billing_subscriptions import PostgresBillingSubscriptions
from .control_plane import ENTITY_ACCESS_SQL, identity_operation


_READ_AND_EXPORT = frozenset({"bookkeeping:read", "bookkeeping:export"})


@dataclass(frozen=True)
class BusinessBillingAccess:
    entity_id: str
    state: SubscriptionState | Literal["beta", "no_subscription", "unconfirmed"]
    capabilities: frozenset[str]


class PostgresBillingAccess:
    """Private bookkeeping access boundary for an authenticated actor.

    Membership, subscription, and seat order are read in one snapshot. This
    projection narrows current role permissions. Provider-specific paid
    capacity and independently authorized recovery paths live outside it.
    """

    def __init__(self, database):
        self.database = database
        self.accounts = PostgresBillingAccounts(database)
        self.subscriptions = PostgresBillingSubscriptions(database)

    def for_member(self, user_id: str, organization_id: str, *, as_of: datetime) -> BusinessBillingAccess:
        with identity_operation(self.database, read_only=True) as connection:
            row = connection.execute(text(ENTITY_ACCESS_SQL + " AND e.organization_id=:org"),
                                     {"user": user_id, "org": organization_id}).mappings().one_or_none()
            if row is None:
                raise IdentityError("forbidden")
            access = EntityAccess(**row)
            granted = access_capabilities(access)
            if access.beta_enrolled:
                return BusinessBillingAccess(access.entity_id, "beta", granted)
            subscription = self.subscriptions.for_organization(organization_id)
            if subscription is None:
                limits = self.accounts.free_limits_for_organization(organization_id, require_unlink_history=True)
                state = "free" if limits is not None else "no_subscription"
            else:
                state = subscription.terms.effective_state(as_of=as_of)
                limits = None
                if state == "free":
                    limits = self.accounts.free_limits_for_organization(organization_id)
                    if limits is None:
                        raise IdentityError("unavailable")
            if limits is not None:
                if user_id not in limits.seated_user_ids:
                    granted = frozenset()
                elif not limits.editable:
                    granted &= _READ_AND_EXPORT
            elif state == "unconfirmed":
                granted &= _READ_AND_EXPORT
            return BusinessBillingAccess(access.entity_id, state, granted)
