from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from tabula_rasa.application.reporting_contracts import LedgerFilter

from tabula_rasa.application.management import management_report

from ..models.management import ManagementReport, ManagementRules
from ..errors import ERROR_RESPONSES, TransportError
from ..models.reporting import LedgerList, RegisterResponse, ReportSummary, ledger_response, register_response, report_response
from .services import Context, service_operation

router = APIRouter(prefix='/api/v1/entities/{entity_id}', tags=['Reporting'], responses=ERROR_RESPONSES)


def date_range(start, end):
    if start and end and start > end:
        raise TransportError('validation')


@router.get('/ledger', response_model=LedgerList, operation_id='query_ledger')
def query_ledger(entity_id: str, request: Request, context: Context, start: date | None = None, end: date | None = None,
                 kind: Literal['All', 'Income', 'Expense', 'Transfer', 'Journal'] = 'All',
                 account_ids: Annotated[list[str] | None, Query()] = None,
                 category_ids: Annotated[list[str] | None, Query()] = None,
                 tag_ids: Annotated[list[str] | None, Query()] = None):
    date_range(start, end)
    with service_operation(request, context, 'reporting') as service:
        return ledger_response(service.query_ledger(LedgerFilter(start=start, end=end, kind=kind,
            account_ids=tuple(account_ids or ()), category_ids=tuple(category_ids or ()), tag_ids=tuple(tag_ids or ())), force_refresh=True))


@router.get('/accounts/{record_id}/register', response_model=RegisterResponse, operation_id='account_register')
def account_register(entity_id: str, record_id: str, request: Request, context: Context,
                     start: date | None = None, end: date | None = None, include_subaccounts: bool = False):
    date_range(start, end)
    with service_operation(request, context, 'reporting') as service:
        snapshot = service.read_ledger(force_refresh=True)
        return register_response(snapshot, service.account_register(
            snapshot, record_id, start=start, end=end, include_subaccounts=include_subaccounts))


@router.get('/reports/summary', response_model=ReportSummary, operation_id='report_summary')
def report_summary(entity_id: str, request: Request, context: Context, start: date | None = None, end: date | None = None,
                   details: bool = False, compare_start: date | None = None, compare_end: date | None = None,
                   compare_as_of: date | None = None):
    if (compare_start or compare_as_of) and not compare_end:
        raise TransportError('validation')
    date_range(compare_start, compare_end)
    date_range(start, end)
    with service_operation(request, context, 'reporting') as service:
        return report_response(service, service.read_ledger(force_refresh=True), start=start, end=end,
                               details=details, compare_start=compare_start, compare_end=compare_end,
                               compare_as_of=compare_as_of)


@router.post('/reports/management', response_model=ManagementReport, operation_id='management_report')
def management(entity_id: str, request: Request, context: Context, rules: ManagementRules,
               start: date | None = None, end: date | None = None,
               compare_start: date | None = None, compare_end: date | None = None):
    date_range(start, end)
    date_range(compare_start, compare_end)
    if compare_start and not compare_end:
        raise TransportError('validation')
    periods = [(start, end)]
    if compare_end:
        periods.append((compare_start, compare_end))
    with service_operation(request, context, 'reporting') as service:
        return management_report(service.read_ledger(force_refresh=True), rules.model_dump(), periods)
