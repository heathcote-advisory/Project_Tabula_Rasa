"""Persistence-neutral ledger queries and existing financial reports."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from decimal import Decimal, getcontext, localcontext

from tabula_rasa.accounting_postings import accounting_postings
from tabula_rasa.errors import StorageNotFoundError
from tabula_rasa.hierarchy import ancestor_ids, hierarchy_paths, ordered_hierarchy
from tabula_rasa.ledger_queries import combine_ledger_entries, filter_ledger_entries
from tabula_rasa.ledger_reporting import (
    account_balances,
    balance_sheet,
    category_activity_rollups,
    monthly_performance,
    presented_balance,
    profit_and_loss,
)

from .reporting_contracts import (
    AccountRegister,
    RegisterRow,
    LedgerEntry,
    LedgerFilter,
    LedgerQuery,
    LedgerQueryRepository,
    LedgerSnapshot,
    PeriodReport,
)


def calculation_records(snapshot: LedgerSnapshot) -> tuple[list[dict], ...]:
    """Adapt native domain projections to the existing pure calculation owner.

    This is an in-memory domain mapping, independent of provider serialization.
    Receipt and recurring metadata are unnecessary for accounting calculations.
    """
    accounts = [asdict(row) for row in snapshot.accounts]
    categories = [asdict(row) for row in snapshot.categories]
    transactions = [
        {
            "id": row.id, "txn_date": row.date.isoformat(), "kind": row.kind,
            "amount": row.amount, "account_id": row.account_id,
            "to_account_id": row.to_account_id, "category_id": row.category_id,
            "tag_ids": row.tag_ids, "created_at": row.created_at,
        }
        for row in snapshot.transactions
    ]
    journals = [
        {
            "id": row.id, "txn_date": row.date.isoformat(),
            "created_at": row.created_at,
            "tag_ids": row.tag_ids,
            "postings": [asdict(posting) for posting in row.postings],
        }
        for row in snapshot.journals
    ]
    return accounts, categories, transactions, journals


def _calculation_context(snapshot: LedgerSnapshot):
    """Keep cent-valued inputs exact, including growth in aggregate totals.

    Scope precision to this calculation without changing the process context.
    The largest input's integer digits, cents, and the number of contributing
    terms bound sum precision; two extra digits cover statement differences.
    """
    amounts = [row.opening_balance for row in snapshot.accounts]
    amounts.extend(row.amount for row in snapshot.transactions)
    amounts.extend(line.amount for row in snapshot.journals for line in row.postings)
    precision = max((value.adjusted() + 3 for value in amounts), default=3)
    return localcontext(prec=max(getcontext().prec, precision + len(str(len(amounts) + 1)) + 2))


class ReportingService:
    """Query one injected ledger; presentation owns labels, frames, and charts."""

    def __init__(self, repository: LedgerQueryRepository) -> None:
        self._repository = repository

    def read_ledger(self, *, force_refresh: bool = False) -> LedgerSnapshot:
        return self._repository.read_ledger(force_refresh=force_refresh)

    def query_ledger(
        self,
        filters: LedgerFilter = LedgerFilter(),
        *,
        force_refresh: bool = False,
        snapshot: LedgerSnapshot | None = None,
    ) -> LedgerQuery:
        snapshot = snapshot if snapshot is not None else self.read_ledger(
            force_refresh=force_refresh
        )
        _, _, transactions, journals = calculation_records(snapshot)
        return self._select_entries(snapshot, filters, transactions, journals)

    @staticmethod
    def _select_entries(snapshot, filters, transactions, journals) -> LedgerQuery:
        selected = filter_ledger_entries(
            combine_ledger_entries(transactions, journals),
            start=filters.start, end=filters.end, kind=filters.kind,
            targets=(
                *(('account', value) for value in filters.account_ids),
                *(('category', value) for value in filters.category_ids),
            ),
            tag_ids=filters.tag_ids,
        )
        transaction_by_id = {row.id: row for row in snapshot.transactions}
        journal_by_id = {f"journal:{row.id}": row for row in snapshot.journals}
        entries = tuple(
            LedgerEntry(
                id=row["id"], kind=row["kind"],
                date=date.fromisoformat(row["txn_date"]),
                amount=Decimal(row["amount"]),
                transaction=transaction_by_id.get(row["id"]),
                journal=journal_by_id.get(row["id"]),
            )
            for row in selected
        )
        return LedgerQuery(snapshot=snapshot, entries=entries)

    def account_register(
        self, snapshot: LedgerSnapshot, account_id: str, *, start: date | None = None,
        end: date | None = None, include_subaccounts: bool = False,
    ) -> AccountRegister:
        accounts, categories, transactions, journals = calculation_records(snapshot)
        by_id = {row["id"]: row for row in accounts}
        if account_id not in by_id:
            raise StorageNotFoundError("Account not found")
        classification = by_id[account_id]["classification"]
        descendants = {key for key in by_id if account_id in ancestor_ids(key, by_id)}
        scope = {account_id}
        if include_subaccounts:
            scope.update(descendants)
        paths = {"account": hierarchy_paths(accounts), "category": hierarchy_paths(categories)}
        with _calculation_context(snapshot):
            # Keep earlier entries for carry-forward. The ledger is newest first.
            query = self._select_entries(snapshot, LedgerFilter(end=end, account_ids=tuple(scope)),
                                         transactions, journals)
            # Expand only selected sources, keeping one entry's postings in memory at a time.
            transactions_by_id = {row["id"]: row for row in transactions}
            journals_by_id = {row["id"]: row for row in journals}

            balance = presented_balance(classification, sum(
                (by_id[key]["opening_balance"] for key in scope), Decimal(0)
            ))
            opening = balance
            rows = []
            for entry in reversed(query.entries):
                if entry.transaction:
                    postings = accounting_postings((transactions_by_id[entry.transaction.id],))
                else:
                    postings = accounting_postings((), (journals_by_id[entry.journal.id],))
                totals = {"Debit": Decimal(0), "Credit": Decimal(0)}
                counterparts = []
                for line in postings:
                    target, identity = line["target_type"], line["target_id"]
                    if target == "account" and identity in scope:
                        totals[line["side"]] += line["amount"]
                    else:
                        counterparts.append(paths[target].get(identity, "Unknown"))
                change = presented_balance(classification, totals["Debit"] - totals["Credit"])
                balance += change
                if start and entry.date < start:
                    opening = balance
                    continue
                rows.append(RegisterRow(entry, tuple(counterparts), totals["Debit"], totals["Credit"], change, balance))
            return AccountRegister(paths["account"][account_id], bool(descendants), opening,
                                   balance - opening, balance, tuple(rows))

    def period_report(
        self, snapshot: LedgerSnapshot, *, start: date | None = None,
        end: date | None = None, decimal_values: bool = False,
    ) -> PeriodReport:
        _, categories, transactions, journals = calculation_records(snapshot)
        with _calculation_context(snapshot):
            return PeriodReport(
                totals=profit_and_loss(
                    transactions, start=start, end=end, journals=journals, categories=categories,
                    decimal_values=decimal_values,
                ),
                monthly=tuple(monthly_performance(
                    transactions, start=start, end=end, journals=journals, categories=categories,
                )),
                expense_categories=tuple(category_activity_rollups(
                    transactions, categories, kind="Expense", start=start, end=end,
                    journals=journals,
                )),
            )

    def account_balances(self, snapshot: LedgerSnapshot, *, decimal_values: bool = False) -> list[dict]:
        accounts, _, transactions, journals = calculation_records(snapshot)
        with _calculation_context(snapshot):
            return account_balances(accounts, transactions, journals=journals, decimal_values=decimal_values)

    def balance_sheet(
        self, snapshot: LedgerSnapshot, *, as_of: date | None = None, decimal_values: bool = False,
    ) -> dict:
        accounts, categories, transactions, journals = calculation_records(snapshot)
        with _calculation_context(snapshot):
            return balance_sheet(
                accounts, transactions, as_of=as_of, journals=journals, categories=categories,
                decimal_values=decimal_values,
            )

    def statements(self, snapshot, *, start, end, compare_start, compare_end, compare_as_of, totals, sheet):
        """Pair statement rows by stable identity from the same ledger read."""
        accounts, categories, transactions, journals = calculation_records(snapshot)
        with _calculation_context(snapshot) as context:
            context.prec += 6  # Percentage scaling and two fractional digits.
            prior = prior_sheet = None
            if compare_end:
                prior = profit_and_loss(transactions, start=compare_start, end=compare_end,
                                        journals=journals, categories=categories, decimal_values=True)
                prior_sheet = balance_sheet(accounts, transactions, as_of=compare_as_of or compare_end,
                                            journals=journals, categories=categories, decimal_values=True)

            def activity(kind, left, right):
                return [
                    dict(id=row["id"], name=row["category"], parent_id=row["parent_id"],
                         direct_balance=row["direct_total"], rollup_balance=row["rollup_total"])
                    for row in category_activity_rollups(
                        transactions, categories, kind=kind, start=left, end=right,
                        journals=journals, decimal_values=True, include_zero_activity=True,
                    )
                ]

            profit = []
            for kind, key in (("Income", "income"), ("Expense", "expenses")):
                profit.extend(_group(key.capitalize(), activity(kind, start, end),
                                     activity(kind, compare_start, compare_end) if prior else None))
                profit.append(_total("Total " + key, totals, prior, key, key.capitalize()))
            profit.append(_total("Net income", totals, prior, "net"))

            balance = []
            for key in ("assets", "liabilities", "equity"):
                balance.extend(_group(key.capitalize(), sheet[key], prior_sheet[key] if prior_sheet else None))
                if key == "equity":
                    balance.append(_total("Current earnings", sheet, prior_sheet, "current_earnings", "Equity"))
                balance.append(_total("Total " + key, sheet, prior_sheet, "total_" + key, key.capitalize()))
            balance.append(_total("Assets - Liabilities - Equity", sheet, prior_sheet, "difference"))
            return {"profit_loss": profit, "balance_sheet": balance}


def _line(label, selected, comparison, depth=0, subtotal=False, group=""):
    change = None if comparison is None else selected - comparison
    percent = change * 100 / abs(comparison) if comparison else None
    return dict(group=group, label=label, depth=depth, subtotal=subtotal, selected=selected,
                comparison=comparison, change=change, percent=percent)


def _total(label, selected, comparison, key, group=""):
    return _line(label, selected[key], comparison[key] if comparison else None,
                 subtotal=True, group=group)


def _group(group, selected, comparison):
    """Emit direct amounts first, then close each subtree with its own rollup."""
    current = {row["id"]: row for row in selected}
    prior = {row["id"]: row for row in comparison or ()}
    combined = prior | current
    parents = {row["parent_id"] for row in combined.values() if row["parent_id"]}

    def amount(row, depth, subtotal=False):
        key = "rollup_balance" if subtotal else "direct_balance"
        identity = row["id"]
        return _line(("Total " if subtotal else "") + row["name"],
                     current.get(identity, {}).get(key, Decimal(0)),
                     prior.get(identity, {}).get(key, Decimal(0)) if comparison is not None else None,
                     depth, subtotal, group)

    pending = []
    for row in ordered_hierarchy(combined.values()):
        depth = len(ancestor_ids(row["id"], combined)) + 1
        while pending and pending[-1]["depth"] >= depth:
            yield pending.pop()
        yield amount(row, depth)
        if row["id"] in parents:
            pending.append(amount(row, depth, True))
    yield from reversed(pending)
