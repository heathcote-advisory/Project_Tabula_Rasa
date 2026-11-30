"""Resolve supplied receipt services and bind mixed-use source ownership."""

from collections.abc import Mapping

from tabula_rasa.receipt_records import document_to_receipt_reference
from .documents import ReceiptRepository, ReceiptService


def mixed_use_receipt_service(
    service: ReceiptService,
    source_service,
    source_id: str,
    expected_source: Mapping[str, object],
) -> ReceiptService:
    """Bind source ownership while keeping the selected document store.

    Native repositories already own metadata acceptance and protected source
    mutations. The internal Sheets composition retains its source-service
    adapter and bounded remote-write reconciliation.
    """
    bind = getattr(service.repository, "for_mixed_use", None)
    repository = (
        bind(source_id, expected_source=expected_source) if bind is not None
        else MixedUseReceiptRepository(service.repository, source_service, source_id, expected_source)
    )
    return service.with_repository(repository)


class MixedUseReceiptRepository:
    """Bind existing source-aware receipt mutations to the neutral receipt port."""

    def __init__(
        self,
        repository: ReceiptRepository,
        source_service,
        source_id: str,
        expected_source: Mapping[str, object],
    ):
        self._repository = repository
        self._source_service = source_service
        self._source_id = source_id
        self._expected_source = expected_source

    def associations(self, profile_key, *, fresh=False):
        return self._repository.associations(profile_key, fresh=fresh)

    def references(self, profile_key, transaction_id, *, fresh=False):
        return self._repository.references(profile_key, transaction_id, fresh=fresh)

    def _refresh_expected_source(self) -> None:
        refreshed_source = self._source_service.get(self._source_id)
        self._expected_source = {
            **self._expected_source,
            "receipt_references": refreshed_source.get("receipt_references", ""),
        }

    def link(self, profile_key, transaction_id, document):
        result = self._source_service.link_receipt(
            self._source_id,
            reference=document_to_receipt_reference(document),
            expected_source=self._expected_source,
        )
        self._refresh_expected_source()
        return result

    def unlink(self, profile_key, transaction_id, storage_key):
        result = self._source_service.unlink_receipt(
            self._source_id, file_id=storage_key, expected_source=self._expected_source
        )
        self._refresh_expected_source()
        return result
