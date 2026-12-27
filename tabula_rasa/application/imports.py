"""Transaction import commands and provider-independent QuickBooks preview."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from tabula_rasa.hierarchy import hierarchy_paths, import_index
from tabula_rasa.quickbooks_import import (
    fingerprint,
    missing_references,
    normalize_rows,
    suggested_account_classification,
    suggested_account_type,
)
from tabula_rasa.reference_data import normalize_payee_name
from tabula_rasa.reference_data import clean_text
from tabula_rasa.errors import StorageValidationError


ImportRow = Mapping[str, Any]


@dataclass(frozen=True)
class TransactionImportContext:
    """One selected ledger's references and existing transaction identities."""

    accounts: Sequence[ImportRow]
    categories: Sequence[ImportRow]
    payees: Sequence[ImportRow]
    transactions: Sequence[ImportRow]
    import_fingerprints: Sequence[str] = ()
    currency_code: str = "USD"


class TransactionImportRepository(Protocol):
    """Batch imports with fresh validation and existing bounded recovery.

    Commands keep reference creation and transaction persistence together in
    the current backend's mutation boundary. They must revalidate against fresh
    references and duplicate identities rather than trusting a displayed preview.
    No worksheet positions, batches, or provider requests cross this port.
    """

    def csv_context(self) -> TransactionImportContext: ...

    def quickbooks_context(self) -> TransactionImportContext: ...

    def import_csv(self, rows: Iterable[ImportRow]) -> list[dict[str, str]]: ...

    def import_quickbooks(
        self, rows: Iterable[ImportRow], *, auto_create: bool = False
    ) -> list[dict[str, str]]: ...


CURRENCY_COLUMNS = frozenset({'currency', 'currency code', 'currency_code'})


def validate_source_currency(rows, currency_code):
    """Currency-free sources use the selected book's unit; explicit units must match."""
    for row in rows:
        for key, value in row.items():
            if str(key).strip().casefold() in CURRENCY_COLUMNS:
                code = '' if value is None else str(value).strip().upper()
                if code and code != currency_code:
                    raise StorageValidationError('Source currency must match the selected book. No currency conversion is supported.')


def preview_quickbooks(
    rows: Iterable[ImportRow],
    context: TransactionImportContext,
    *,
    auto_create: bool = False,
) -> dict[str, Any]:
    """Apply the existing mapping, reference proposals, and duplicate rules."""
    source_rows = list(rows)
    validate_source_currency(source_rows, context.currency_code)
    accounts = {str(item["id"]): dict(item) for item in context.accounts}
    categories = {str(item["id"]): dict(item) for item in context.categories}
    new_accounts, new_categories = missing_references(
        source_rows, accounts.values(), categories.values()
    )
    if auto_create:
        for name in new_accounts:
            item = {
                "id": f"pending-account:{name.casefold()}",
                "name": name,
                "active": True,
            }
            accounts[item["id"]] = item
        for name, kind in new_categories:
            item = {
                "id": f"pending-category:{kind}:{name.casefold()}",
                "name": name,
                "kind": kind,
            }
            categories[item["id"]] = item
    resolved = {}
    normalized, errors = normalize_rows(
        source_rows, accounts.values(), categories.values(), resolved=resolved
    )
    payee_names = {
        normalize_payee_name(item["name"]): item["name"] for item in context.payees
    }
    existing = {fingerprint(item) for item in context.transactions} | set(context.import_fingerprints)
    seen: set[str] = set()
    ready: list[dict[str, str]] = []
    duplicate_rows: list[int] = []
    for item in normalized:
        payee_key = normalize_payee_name(item.get("payee", ""))
        if payee_key:
            item["payee"] = payee_names.setdefault(payee_key, item["payee"])
        row_number = int(item.pop("_source_row"))
        identity = fingerprint(item)
        if identity in existing or identity in seen:
            duplicate_rows.append(row_number)
        else:
            seen.add(identity)
            ready.append(item)
    counts = {
        kind: sum(item["kind"] == kind for item in ready)
        for kind in ("Income", "Expense", "Transfer")
    }
    return {
        "rows": ready,
        "paths": _preview_paths(accounts.values(), categories.values(), resolved),
        "errors": errors,
        "duplicate_rows": duplicate_rows,
        "new_accounts": new_accounts,
        "new_account_types": {
            name: suggested_account_type(name) for name in new_accounts
        },
        "new_account_classifications": {
            name: suggested_account_classification(name, suggested_account_type(name))
            for name in new_accounts
        },
        "new_categories": new_categories,
        "summary": {"ready": len(ready), "duplicates": len(duplicate_rows), **counts},
    }


def _preview_paths(accounts, categories, resolved):
    account_paths = hierarchy_paths(accounts)
    category_paths = hierarchy_paths(categories)
    return {
        number: (account_paths[source], account_paths[split] if split else category_paths[category])
        for number, (source, split, category) in resolved.items()
    }


def csv_transaction_inputs(rows: Iterable[ImportRow], context: TransactionImportContext, *, preview_errors=None):
    """Shared CSV field/reference mapping; transaction rules validate the commands."""
    accounts = import_index(context.accounts, str.casefold)
    categories = import_index(context.categories, str.casefold, categories=True)
    result = []
    for index, row in enumerate(rows, 2):
        kind = clean_text(row.get('Type'), 'Type', required=True).title()
        if kind not in {'Income', 'Expense'}:
            raise StorageValidationError(f'CSV row {index}: Type must be Income or Expense')
        account_name = clean_text(row.get('Account'), 'Account', required=True)
        category_name = clean_text(row.get('Category'), 'Category', required=True)
        account_key = account_name.casefold()
        category_key = (category_name.casefold(), kind)
        account = accounts.get(account_key)
        category = categories.get(category_key)
        if account is None or category is None:
            ambiguous = ((account_key in accounts and account is None)
                         or (category_key in categories and category is None))
            reason = 'ambiguous account or category. Supply a unique full path.' if ambiguous else 'unknown account or category.'
            message = f'CSV row {index}: {reason}'
            if preview_errors is None:
                raise StorageValidationError(message)
            preview_errors.append(message)
            result.append(None)
            continue
        result.append({
            'txn_date': row.get('Date'), 'kind': kind, 'amount': row.get('Amount'),
            'account_id': account['id'], 'category_id': category['id'],
            'description': row.get('Description', ''), 'reference': row.get('Reference', ''),
            'new_payee_name': clean_text(row.get('Payee', ''), 'New payee'),
        })
    return result


class TransactionImportService:
    """One import boundary shared by ordinary UI and future API callers."""

    def __init__(self, repository: TransactionImportRepository) -> None:
        self._repository = repository

    def preview_quickbooks(
        self, rows: Iterable[ImportRow], *, auto_create: bool = False
    ) -> dict[str, Any]:
        return preview_quickbooks(
            rows, self._repository.quickbooks_context(), auto_create=auto_create
        )

    def preview_csv(self, rows):
        context = self._repository.csv_context()
        validate_source_currency(rows, context.currency_code)
        errors = []
        inputs = csv_transaction_inputs(rows, context, preview_errors=errors)
        resolved = {number: (item['account_id'], None, item['category_id'])
                    for number, item in enumerate(inputs, 2) if item}
        return _preview_paths(context.accounts, context.categories, resolved), errors

    def import_csv(self, rows: Iterable[ImportRow]) -> list[dict[str, str]]:
        return self._repository.import_csv(rows)

    def import_quickbooks(
        self, rows: Iterable[ImportRow], *, auto_create: bool = False
    ) -> list[dict[str, str]]:
        return self._repository.import_quickbooks(rows, auto_create=auto_create)
