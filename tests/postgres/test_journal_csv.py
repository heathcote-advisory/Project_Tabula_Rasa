"""Synthetic native storage, replay, audit boundary and protected edits."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from tabula_rasa.errors import StorageValidationError
from tabula_rasa.infrastructure.postgres.accounting import PostgresJournalRepository
from tests.postgres.core_support import expense
from tests.postgres.test_http_baselines import HEADERS, PREFIX, commercial as commercial, snapshot
from tests.postgres.test_http_transaction_imports import upload
from tests.test_journal_csv import HEADER, ZERO

LINKS = ZERO.replace("Trading Asset", "cash").replace("Trading Liability", "bank")
MIXED = """2026-01-01,QBO-7,Adjust,category,sales,25.00,,Vendor,Refund
2026-01-01,QBO-7,Adjust,account,cash,,0.00,,Link
2026-01-01,QBO-7,Adjust,category,office,,25.00,,Reversal
"""
DATA = (HEADER + LINKS + MIXED).encode()


def test_preview_concurrent_retries_register_edit_and_isolation(database, commercial):
    alpha, beta, clients, _ = commercial
    client = clients[0]
    before = snapshot(database)
    result = upload(client, "journals/preview", DATA).json()
    assert result["ready"] == 2 and result["total_rows"] == 5 and snapshot(database) == before
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda c: upload(c, "journals", DATA), clients))
    assert sorted(response.json()["imported_count"] for response in responses) == [0, 2]
    assert not beta.journals.list()
    assert upload(client, "journals/preview", DATA).json()["duplicates"] == ["QBO-900003", "QBO-7"]
    rows = client.get(PREFIX + "ledger", params={"kind": "Journal"}).json()["items"]
    zero = next(row for row in rows if row["reference"] == "QBO-900003")
    assert [(p["side"], p["amount"]) for p in zero["postings"]] == [("Debit", "0.00")] * 2
    path = PREFIX + "journals/" + zero["record_id"]
    entry = client.get(path).json()
    changes = {key: entry[key] for key in ("txn_date", "reference", "description", "tag_ids", "postings")}
    changes["postings"][0]["description"] = "Edited"
    response = client.patch(path, json={"baseline": entry["baseline"], "changes": changes}, headers=HEADERS)
    assert response.status_code == 200 and response.json()["postings"] == changes["postings"]
    assert upload(client, "journals", DATA).status_code == 422
    assert len(alpha.journals.list()) == 3


def test_period_preview_is_scoped_and_close_after_preview_blocks_the_batch(database, commercial):
    from tests.postgres.test_periods import close, operator
    from tabula_rasa.infrastructure.postgres.periods import PostgresPeriodRepository

    alpha, beta, (client, _), _ = commercial
    close(database, beta, "2026-01-01")
    result = upload(client, "journals/preview", DATA).json()
    assert result["ready"] == 2
    assert result["journals"][1]["postings"][0] == {"row": 4, "target": "sales", "payee": "Vendor"}
    close(database, alpha, "2026-01-01")
    before = snapshot(database)
    assert upload(client, "journals", DATA).status_code == 422
    result = upload(client, "journals/preview", DATA).json()
    assert [group["status"] for group in result["journals"]] == ["ready", "blocked"]
    assert "Row 4: accounting period is closed" in result["errors"][0]
    assert snapshot(database) == before
    with operator(database):
        PostgresPeriodRepository(database, "alpha").configure(enabled=False, reason="Disable control")
    assert upload(client, "journals/preview", DATA).json()["ready"] == 2


def test_commit_revalidates_references_and_rolls_back(database, commercial, monkeypatch):
    alpha, beta, (client, _), _ = commercial
    beta.accounts.create("Foreign", "Bank")
    assert "Missing" in upload(client, "journals/preview", DATA.replace(b"bank", b"Foreign")).json()["errors"][0]
    assert upload(client, "journals/preview", DATA).json()["ready"] == 2
    original = PostgresJournalRepository.insert_journal

    def fail_second(self, connection, **entry):
        if entry["reference"] == "QBO-7":
            raise StorageValidationError("Synthetic failure")
        original(self, connection, **entry)

    before = snapshot(database)
    with monkeypatch.context() as patch:
        patch.setattr(PostgresJournalRepository, "insert_journal", fail_second)
        assert upload(client, "journals", DATA).status_code == 422
    assert snapshot(database) == before
    alpha.transactions.create(transaction_id="taken", **expense(reference="QBO-7"))
    before = snapshot(database)
    assert upload(client, "journals", DATA).status_code == 422
    assert snapshot(database) == before


def test_remap_flat_records_in_place_and_replay(commercial):
    alpha, beta, (client, _), _ = commercial
    targets = []
    for service, names, kind in [
        (alpha.accounts, ["Cash & Cash Equivalents", "Stablecoins", "USDC - Coinbase"], "Bank"),
        (alpha.categories, ["Trading & Arbitrage Income", "Funding Fee Income", "Funding Fee Expense"], "Income"),
    ]:
        root = service.create(names[0], kind)
        middle = service.create(names[1], kind, parent_id=root["id"])
        flat = service.create(":".join(names), kind)
        targets.append((service, names, root, middle, flat))
    data = (HEADER + "2026-02-01,QBO-8,,account," + targets[0][-1]["name"] + ",1,,,\n"
            + "2026-02-01,QBO-8,,category," + targets[1][-1]["name"] + ",,1,,\n").encode()
    assert upload(client, "journals", data).json()["imported_count"] == 1
    for service, names, root, middle, flat in targets:
        count = len(service.list())
        saved = service.update(flat["id"], expected=flat, name=names[2], parent_id=middle["id"])
        assert saved["id"] == flat["id"] and len(service.list()) == count
        with pytest.raises(StorageValidationError):
            service.update(root["id"], parent_id=flat["id"])
    preview = upload(client, "journals/preview", data).json()["journals"][0]
    assert preview["status"] == "duplicate"
    assert [line["target"] for line in preview["postings"]] == [" › ".join(item[1]) for item in targets]
    assert upload(client, "journals", data).json()["imported_count"] == 0
    journal = next(row for row in alpha.journals.list() if row["reference"] == "QBO-8")
    assert [p["target_id"] for p in journal["postings"]] == [target[-1]["id"] for target in targets]
    with pytest.raises(StorageValidationError):
        beta.categories.create("Foreign", "Income", parent_id=targets[1][-1]["id"])
