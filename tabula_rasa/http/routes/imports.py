"""Explicit file preparation and confirmed entity-scoped import commands."""

from fastapi import APIRouter, Query, Request
from starlette.concurrency import run_in_threadpool

from tabula_rasa.application.import_files import prepare_csv_import, prepare_quickbooks_import
from tabula_rasa.application.journal_csv import COLUMNS
from tabula_rasa.errors import StorageValidationError
from ..errors import ERROR_RESPONSES
from ..models.imports import (
    ImportAccountProposal, ImportCategoryProposal, ImportSummary, QuickBooksImportPreview,
    TransactionCsvPreview, TransactionImportResult, JournalCsvPreview, JournalImportResult,
)
from .services import Context, service_operation
from .import_upload import BINARY_UPLOAD, read_import_upload


router = APIRouter(prefix="/api/v1/entities/{entity_id}/imports", tags=["Imports"], responses=ERROR_RESPONSES)


def _preview_rows(prepared, paths, *, split, limit):
    """Keep uploaded cells verbatim, including any custom columns."""
    columns = list(prepared.columns)
    for field in ("Account", split):
        label = field + " path"
        while label in columns:
            label += " (resolved)"
        columns.append(label)
    rows = [{**row, **dict(zip(columns[-2:], paths.get(number, ("", "")), strict=True))}
            for number, row in enumerate(prepared.rows[:limit], 2)]
    return dict(columns=columns, source_rows=rows, total_rows=len(prepared.rows))


@router.post("/csv/prepare", response_model=TransactionCsvPreview,
             operation_id="prepare_transaction_csv", openapi_extra=BINARY_UPLOAD)
async def prepare_transaction_csv(entity_id: str, request: Request, context: Context):
    content = await read_import_upload(request)

    def prepare():
        try:
            prepared = prepare_csv_import(content)
        except StorageValidationError as error:
            # Preparation errors contain only fixed guidance and required headers.
            return TransactionCsvPreview(columns=[], source_rows=[], total_rows=0, errors=[str(error)])
        with service_operation(request, context, "imports") as service:
            paths, errors = service.preview_csv(prepared.rows)
        return TransactionCsvPreview(**_preview_rows(prepared, paths, split="Category", limit=20), errors=errors)
    return await run_in_threadpool(prepare)


@router.post("/quickbooks/preview", response_model=QuickBooksImportPreview,
             operation_id="preview_quickbooks_transactions", openapi_extra=BINARY_UPLOAD)
async def preview_quickbooks_transactions(entity_id: str, request: Request, context: Context,
                                         filename: str = Query(min_length=1, max_length=255), auto_create: bool = False):
    content = await read_import_upload(request)

    def preview():
        try:
            prepared = prepare_quickbooks_import(filename, content)
        except StorageValidationError as error:
            return QuickBooksImportPreview(columns=[], source_rows=[], total_rows=0,
                summary=ImportSummary(ready=0, duplicates=0, Income=0, Expense=0, Transfer=0,
                                      validation_errors=1, conversion_errors=0),
                errors=[str(error)], conversion_errors=[], duplicate_rows=[], new_accounts=[], new_categories=[])
        with service_operation(request, context, "imports") as service:
            result = service.preview_quickbooks(prepared.rows, auto_create=auto_create)
        return QuickBooksImportPreview(
            **_preview_rows(prepared, result["paths"], split="Split", limit=50),
            summary=ImportSummary(**result["summary"], validation_errors=len(result["errors"]),
                                  conversion_errors=len(prepared.conversion_errors)),
            errors=result["errors"], conversion_errors=prepared.conversion_errors,
            duplicate_rows=result["duplicate_rows"],
            new_accounts=[ImportAccountProposal(name=name, type=result["new_account_types"][name],
                         classification=result["new_account_classifications"][name]) for name in result["new_accounts"]],
            new_categories=[ImportCategoryProposal(name=name, kind=kind) for name, kind in result["new_categories"]],
        )
    return await run_in_threadpool(preview)


@router.post("/csv", response_model=TransactionImportResult, operation_id="import_transaction_csv", openapi_extra=BINARY_UPLOAD)
async def import_transaction_csv(entity_id: str, request: Request, context: Context):
    content = await read_import_upload(request)

    def commit():
        prepared = prepare_csv_import(content)
        with service_operation(request, context, "imports") as service:
            rows = service.import_csv(prepared.rows)
        return TransactionImportResult(imported_count=len(rows), transaction_ids=[row["id"] for row in rows])
    return await run_in_threadpool(commit)


@router.post("/quickbooks", response_model=TransactionImportResult,
             operation_id="import_quickbooks_transactions", openapi_extra=BINARY_UPLOAD)
async def import_quickbooks_transactions(entity_id: str, request: Request, context: Context,
                                        filename: str = Query(min_length=1, max_length=255), auto_create: bool = False):
    content = await read_import_upload(request)

    def commit():
        prepared = prepare_quickbooks_import(filename, content)
        if prepared.conversion_errors:
            raise StorageValidationError("Correct the QuickBooks conversion errors before submitting.")
        with service_operation(request, context, "imports") as service:
            rows = service.import_quickbooks(prepared.rows, auto_create=auto_create)
        return TransactionImportResult(imported_count=len(rows), transaction_ids=[row["id"] for row in rows])
    return await run_in_threadpool(commit)


@router.post("/journals/preview", response_model=JournalCsvPreview,
             operation_id="preview_journal_csv", openapi_extra=BINARY_UPLOAD)
async def preview_journal_csv(entity_id: str, request: Request, context: Context):
    content = await read_import_upload(request)

    def preview():
        with service_operation(request, context, "journals") as service:
            try:
                summary = service.import_csv(content)
            except StorageValidationError as error:
                return JournalCsvPreview(columns=COLUMNS, journals=[], source_rows=[], total_rows=0, journal_count=0,
                                         ready=0, debits="0.00", credits="0.00", duplicates=[],
                                         conflicts=[], missing_targets=[], errors=[str(error)])
        return JournalCsvPreview(columns=COLUMNS, **summary)
    return await run_in_threadpool(preview)


@router.post("/journals", response_model=JournalImportResult,
             operation_id="import_journal_csv", openapi_extra=BINARY_UPLOAD)
async def import_journal_csv(entity_id: str, request: Request, context: Context):
    content = await read_import_upload(request)

    def commit():
        with service_operation(request, context, "journals") as service:
            summary = service.import_csv(content, commit=True)
        return JournalImportResult(imported_count=summary["ready"])
    return await run_in_threadpool(commit)
