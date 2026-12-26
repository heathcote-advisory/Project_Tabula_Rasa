"""Balanced journal workflows shared by the current UI and future API."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any
from uuid import uuid4

from tabula_rasa.errors import StorageConflictError
from tabula_rasa.journal import normalize_journal_input
from tabula_rasa.ledger_validation import iso_date
from tabula_rasa.reference_data import clean_text

from .accounting_contracts import JournalRepository, JournalEntry
from .contracts import ExpectedRecord


class JournalService:
    """Normalize/balance postings; persist through the selected entry port."""

    def __init__(self, repository: JournalRepository, *, payees=None) -> None:
        self._repository = repository
        self._create_payee = payees.create if payees is not None else None

    def list(
        self,
        *,
        start: date | str | None = None,
        end: date | str | None = None,
        fresh: bool = False,
    ) -> list[JournalEntry]:
        return self._repository.list(
            start=iso_date(start) if start is not None else None,
            end=iso_date(end) if end is not None else None,
            fresh=fresh,
        )

    def get(self, entry_id: str, *, fresh: bool = False) -> JournalEntry:
        return self._repository.get(
            clean_text(entry_id, "Journal entry ID", required=True), fresh=fresh
        )

    def import_csv(self, content: bytes, *, commit: bool = False):
        from .journal_csv import read_journal_csv

        rows = read_journal_csv(content)
        summary = self._repository.import_csv(rows, commit=commit)
        return {**summary, "source_rows": rows[:20]}

    def create(
        self,
        *,
        entry_id: str,
        txn_date: date | str,
        description: str = "",
        reference: str = "",
        tag_ids=(),
        postings: Iterable[Mapping[str, Any]],
    ) -> JournalEntry:
        entry_id = clean_text(entry_id, "Journal entry ID", required=True)
        return self._repository.create(
            entry_id=entry_id,
            txn_date=iso_date(txn_date),
            description=clean_text(description, "Journal description"),
            postings=normalize_journal_input(entry_id, postings),
            reference=reference, tag_ids=tag_ids, create_payee=self._create_payee,
        )

    def update(
        self,
        entry_id: str,
        *,
        expected: ExpectedRecord,
        txn_date: date | str | None = None,
        description: str | None = None,
        reference: str | None = None,
        tag_ids=None,
        postings: Iterable[Mapping[str, Any]] | None = None,
    ) -> JournalEntry:
        entry_id = clean_text(entry_id, "Journal entry ID", required=True)
        return self._repository.update(
            entry_id,
            expected=expected,
            txn_date=iso_date(txn_date) if txn_date is not None else None,
            description=clean_text(description, "Journal description")
            if description is not None
            else None,
            postings=normalize_journal_input(entry_id, postings)
            if postings is not None
            else None,
            reference=reference, tag_ids=tag_ids, create_payee=self._create_payee,
        )

    def copy_draft(self, entry_id: str, *, expected: ExpectedRecord) -> dict[str, Any]:
        current = self.get(entry_id, fresh=True)
        if expected.get("baseline") != current.get("baseline") or not expected.get("baseline"):
            raise StorageConflictError("Journal changed since it was loaded.", code="stale")
        return {
            "txn_date": current["txn_date"], "description": current["description"],
            "reference": current.get("reference", ""), "tag_ids": current.get("tag_ids", []),
            "postings": [
                {**{key: line[key] for key in (
                    "target_type", "target_id", "side", "amount", "payee_id", "description",
                )}, "id": str(uuid4())}
                for line in current["postings"]
            ],
        }

    def delete(self, entry_id: str, *, expected: ExpectedRecord) -> None:
        return self._repository.delete(
            clean_text(entry_id, "Journal entry ID", required=True), expected=expected
        )

    def prepare_depreciation(self, asset, references, transactions, *, through, adjustment_date=None):
        """Prepare due expenses or explicitly requested adjustment journals.

        A repository invokes this with fresh asset/history/references inside its
        source mutation boundary. A correction uses the net of all prior events.
        """
        from tabula_rasa.asset import prepare_asset
        from tabula_rasa.depreciation_posting import (
            posted_asset_schedule,
            depreciation_entry_id,
            validate_depreciation_accounts,
            validate_depreciation_history,
        )
        from tabula_rasa.errors import StorageConflictError, StorageValidationError
        from tabula_rasa.transaction import prepare_transaction

        asset = prepare_asset(
            asset, asset_id=asset["id"], created_at=asset["created_at"]
        )
        validate_depreciation_accounts(
            asset,
            references.accounts,
            references.categories,
            required=True,
            active=True,
        )
        history = [
            record
            for record in transactions
            if str(record.get("source_type") or "").strip().lower() == "depreciation"
            and str(record.get("source_id") or "").strip() == asset["id"]
        ]
        annual = bool(asset.get("useful_life_years"))
        if not annual:
            validate_depreciation_history([asset], history, references.accounts, references.categories)
            if adjustment_date:
                raise StorageValidationError("Adjustments are available for annual depreciation")
        if adjustment_date and adjustment_date < through:
            raise StorageValidationError("The adjustment date must be on or after the selected cutoff")
        adjustment_number = sum(bool(row.get("depreciation_revision")) for row in history)
        schedule = posted_asset_schedule(asset, history)

        existing = {}
        for record in transactions:
            identity = str(record.get("id") or "").strip()
            if identity in existing:
                raise StorageConflictError("Transaction IDs must be unique")
            existing[identity] = record
        pending = []
        for period in schedule:
            if period.scheduled_date.isoformat() > through:
                break
            identity = depreciation_entry_id(asset["id"], period.sequence)
            if identity in existing:
                record = existing[identity]
                if (
                    str(record.get("source_type") or "").strip().lower()
                    != "depreciation"
                    or str(record.get("source_id") or "").strip() != asset["id"]
                ):
                    raise StorageConflictError(
                        "Depreciation entry ID is already in use"
                    )
                if adjustment_date and period.posting_status == "Adjustment due":
                    adjustment_number += 1
                    pending.append(dict(
                        id=depreciation_entry_id(asset["id"], -adjustment_number),
                        depreciation_sequence=period.sequence,
                        event_sequence=-adjustment_number,
                        txn_date=adjustment_date,
                        amount=period.depreciation_amount - period.posted_amount,
                        description=f"Depreciation adjustment · {asset['name']} · {period.tax_year_end}",
                    ))
                continue
            if adjustment_date:
                continue

            def reject_inline(name):
                raise ValueError(
                    "Depreciation postings cannot create managed references"
                )

            period_label = period.tax_year_end or f"Quarter {period.sequence}"
            record = prepare_transaction(
                dict(
                    txn_date=period.scheduled_date,
                    kind="Expense",
                    amount=period.depreciation_amount,
                    account_id=asset["accumulated_depreciation_account_id"],
                    category_id=asset["depreciation_expense_account_id"],
                    description=f"Asset depreciation · {asset['name']} · {period_label}",
                    reference=asset["reference"],
                ),
                transaction_id=identity,
                accounts=references.accounts,
                categories=references.categories,
                payees=references.payees,
                tags=references.tags,
                create_payee=reject_inline,
                create_tag=reject_inline,
                allow_zero_amount=True,
            )
            record.update(source_type="depreciation", source_id=asset["id"])
            pending.append(record)
        return pending
