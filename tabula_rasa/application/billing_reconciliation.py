"""Reconcile verified event triggers against provider-independent terms."""

from dataclasses import dataclass
from typing import Literal

from .billing_policy import SubscriptionTerms
from .identity import IdentityError


@dataclass(frozen=True)
class VerifiedSubscriptionEvent:
    provider: str
    provider_scope: str
    provider_event_id: str
    provider_subscription_id: str


@dataclass(frozen=True)
class ReconciledSubscription:
    plan_key: str
    plan_version: int
    terms: SubscriptionTerms


@dataclass(frozen=True)
class ReconciliationTarget:
    account_id: str
    version: int
    already_applied: bool = False


def reconcile_subscription_event(
    repository, event: VerifiedSubscriptionEvent, read_authoritative,
) -> Literal["unmapped", "unavailable", "stale", "applied", "duplicate"]:
    """Load the account version before asking the adapter for current terms.

    Only a verified event can enter this workflow. Its delivery order and
    payload do not determine access. The adapter returns None for an expected
    outage or unconfirmed state. A concurrent write requires a fresh read.
    """
    target = repository.reconciliation_target(event)
    if target is None:
        return "unmapped"
    if target.already_applied:
        return "duplicate"
    snapshot = read_authoritative(event)
    if snapshot is None:
        return "unavailable"
    try:
        applied = repository.apply_verified_event(
            target.account_id, event, expected_version=target.version, plan_key=snapshot.plan_key,
            plan_version=snapshot.plan_version, terms=snapshot.terms,
        )
    except IdentityError as error:
        if error.code == "stale":
            return "stale"
        raise
    return "applied" if applied else "duplicate"
