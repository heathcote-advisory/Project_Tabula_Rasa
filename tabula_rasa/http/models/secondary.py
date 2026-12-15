"""Secondary bookkeeping transport contracts; rules remain service-owned."""

import json
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_serializer

from tabula_rasa.reference_data import normalize_tag_ids
from .accounts import DecimalString
from .common import DTO
from .mutations import ProtectedMutation, RecordBulkSelection
from .accounting import TransactionBulkChanges


class ExpenseFields(DTO):
    txn_date: str
    account_id: str
    category_id: str
    payee_id: str = ''
    tag_ids: list[str] = Field(default_factory=list)
    description: str = ''
    reference: str = ''
    new_payee_name: str = ''
    new_tag_name: str = ''


class MixedUseChanges(ExpenseFields):
    total_expense: DecimalString
    business_use_percentage: DecimalString
    allocation_rationale: str


class MixedUseCreate(MixedUseChanges):
    source_id: str
    linked_transaction_id: str
    copied_from_source_id: str = ''


class MixedUse(MixedUseChanges):
    id: str
    linked_transaction_id: str
    allocated_amount: DecimalString
    ledger_status: str
    recurring_schedule_id: str
    recurring_scheduled_date: str
    recurring_occurrence_type: str
    baseline: str


class MixedUseList(DTO):
    items: list[MixedUse]


class MixedUseUpdate(ProtectedMutation):
    changes: MixedUseChanges


class MixedUseBulkUpdate(RecordBulkSelection):
    changes: TransactionBulkChanges


class MixedUseDocumentLink(ProtectedMutation):
    document_id: str


class AllocationRequest(DTO):
    total_expense: DecimalString
    business_use_percentage: DecimalString


class Allocation(DTO):
    total_expense: DecimalString
    business_use_percentage: DecimalString
    allocated_amount: DecimalString


class RecurringChanges(DTO):
    name: str
    recurrence_unit: str
    recurrence_interval: str = '1'
    end_date: str = ''
    amount: str = '0.00'
    total_expense: str = ''
    business_use_percentage: str = ''
    allocation_rationale: str = ''
    account_id: str
    category_id: str
    payee_id: str = ''
    tag_ids: list[str] = Field(default_factory=list)
    description: str = ''
    reference: str = ''


class RecurringCreate(RecurringChanges):
    schedule_id: str
    start_date: str
    source_kind: str = 'transaction'


class Recurring(RecurringChanges):
    id: str
    start_date: str
    source_kind: str
    status: str
    next_due_date: str
    latest_current_occurrence_date: str
    attention_code: str
    attention_message: str
    baseline: str


class RecurringList(DTO):
    items: list[Recurring]


class RecurringUpdate(ProtectedMutation):
    changes: RecurringChanges


class OrdinaryExpenseChanges(ExpenseFields):
    amount: DecimalString


class ExpenseRecurringConversion(ProtectedMutation):
    schedule_id: str
    name: str
    recurrence_unit: str
    recurrence_interval: str = '1'
    end_date: str = ''
    changes: OrdinaryExpenseChanges


class Occurrence(DTO):
    id: str
    txn_date: str
    amount: DecimalString
    recurring_schedule_id: str
    recurring_scheduled_date: str
    recurring_occurrence_type: str
    source_type: str = ''
    source_id: str = ''


class RecurringDetail(DTO):
    can_delete: bool = False
    schedule: Recurring
    occurrences: list[Occurrence]
    mixed_sources: list[MixedUse]


class ReconcileRequest(DTO):
    through_date: str


class ReconcileResult(DTO):
    queued_count: int = 0
    execution_mode: Literal['explicit', 'worker'] = 'explicit'
    generated_count: int
    attention_count: int

    @model_serializer(mode='wrap')
    def preserve_explicit_response(self, handler):
        result = handler(self)
        if self.execution_mode == 'explicit':
            result.pop('queued_count', None)
            result.pop('execution_mode', None)
        return result


class ShortTaxYear(DTO):
    start: str
    end: str


class AssetFields(DTO):
    name: str
    asset_type: str
    notes: str = ''
    acquisition_date: str
    depreciation_start_date: str
    cost_basis: DecimalString
    salvage_value: DecimalString = '0.00'
    useful_life_quarters: str = ''
    useful_life_years: str = ''
    depreciation_convention: str = 'actual'
    rounding_unit: str = 'cents'
    short_tax_years: list[ShortTaxYear] = Field(default_factory=list)
    depreciation_expense_account_id: str = ''
    accumulated_depreciation_account_id: str = ''
    payee_id: str = ''
    tag_ids: list[str] = Field(default_factory=list)
    reference: str = ''
    source_transaction_id: str = ''


class AssetCreate(AssetFields):
    asset_id: str


class AssetChanges(AssetFields):
    status: str = 'active'
    retired_date: str = ''


class Asset(AssetChanges):
    id: str
    depreciation_method: str
    baseline: str


class AssetList(DTO):
    items: list[Asset]


class AssetTypes(DTO):
    items: list[str]


class AssetUpdate(ProtectedMutation):
    changes: AssetChanges


class DepreciationPeriod(DTO):
    sequence: int
    scheduled_date: str
    depreciation_amount: DecimalString
    cumulative_depreciation: DecimalString
    remaining_book_value: DecimalString
    is_override: bool
    override_reason: str
    posting_status: str
    journal_entry_id: str
    tax_year_start: str
    tax_year_end: str
    is_short_year: bool
    recovery_months: str
    unrounded_amount: str
    generated_amount: str
    override_editor: str
    override_timestamp: str
    posted_amount: str
    adjustment_amount: str
    remaining_basis: str


class AssetDetail(DTO):
    asset: Asset
    schedule: list[DepreciationPeriod]
    history: list[Occurrence]
    terms_locked: bool
    posting_accounts_locked: bool
    can_delete: bool


class AssetPost(ProtectedMutation):
    adjustment_date: str | None = None
    through_date: str


class AssetPostResult(DTO):
    posted_count: int
    entry_ids: list[str]


class AssetOverride(ProtectedMutation):
    amount: DecimalString
    reason: str
    as_of_date: str


def project(model, row):
    values = {name: row[name] for name in model.model_fields if name in row}
    if 'tag_ids' in values:
        values['tag_ids'] = normalize_tag_ids(values['tag_ids'])
    return model(**values)


def recurring_response(row):
    return project(Recurring, row)


def mixed_response(row):
    return project(MixedUse, row)


def asset_response(row):
    return project(Asset, dict(row, short_tax_years=json.loads(row.get('short_tax_years') or '[]')))


def occurrence_response(row):
    # Depreciation history has source provenance but no recurring provenance.
    values = {name: row.get(name, '') for name in Occurrence.model_fields}
    return Occurrence(**values)


def short_decimal(value):
    return format(value, '.8f').rstrip('0').rstrip('.') if value is not None else ''


def asset_detail_response(detail):
    periods = [DepreciationPeriod(
        sequence=period.sequence, scheduled_date=period.scheduled_date.isoformat(),
        depreciation_amount=format(period.depreciation_amount, '.2f'),
        cumulative_depreciation=format(period.cumulative_depreciation, '.2f'),
        remaining_book_value=format(period.remaining_book_value, '.2f'),
        is_override=period.is_override, override_reason=period.override_reason,
        remaining_basis=format(period.remaining_book_value - Decimal(detail['asset']['salvage_value']), '.2f'),
        tax_year_start=str(period.tax_year_start or ''), tax_year_end=str(period.tax_year_end or ''),
        is_short_year=period.is_short_year, recovery_months=short_decimal(period.recovery_months),
        unrounded_amount=short_decimal(period.unrounded_amount),
        generated_amount=format(period.generated_amount, '.2f') if period.generated_amount is not None else '',
        override_editor=period.override_editor, override_timestamp=period.override_timestamp,
        posted_amount=format(period.posted_amount, '.2f') if period.posted_amount is not None else '',
        adjustment_amount=format(period.depreciation_amount - period.posted_amount, '.2f')
        if period.posted_amount is not None else '',
        posting_status=period.posting_status, journal_entry_id=period.journal_entry_id,
    ) for period in detail['schedule']]
    return AssetDetail(asset=asset_response(detail['asset']), schedule=periods,
                       history=[occurrence_response(row) for row in detail['history']],
                       **{field: detail[field] for field in ('terms_locked', 'posting_accounts_locked', 'can_delete')})
