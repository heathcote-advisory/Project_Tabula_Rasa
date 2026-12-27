"""Synthetic journal files, with no workbook or live services."""

from datetime import date

import pytest

from tabula_rasa.application.financial_csv import prepare_financial_csv_exports
from tabula_rasa.application.import_files import read_csv_upload
from tabula_rasa.application.journal_csv import COLUMNS, plan_journals, read_journal_csv
from tabula_rasa.errors import StorageValidationError
from tabula_rasa.journal import normalize_journal_postings, JournalValidationError
from tabula_rasa.ledger_reporting import balance_sheet, profit_and_loss
from tabula_rasa.transaction import TransactionReferences
from tests.test_financial_csv import csv_rows
from tests.test_journal_reporting import ACCOUNTS, CATEGORIES

HEADER = "Date,Reference,Memo,Account type,Account,Debit,Credit,Payee,Description\n"
EXAMPLE = """2025-05-23,QBO-900001,Split expense,account,Chase Ink Unlimited,,250.00,Example Vendor,Card charge
2025-05-23,QBO-900001,Split expense,category,Regulatory Filing Fees,125.00,,Example Vendor,"Registration, Delaware"
2025-05-23,QBO-900001,Split expense,category,Regulatory Filing Fees,125.00,,Example Vendor,"Registration, Connecticut"
2026-03-31,QBO-900002,Valuation,category,MTM Losses (Crypto),40.25,,,Unrealized loss
2026-03-31,QBO-900002,Valuation,account,Crypto Spot:BTC - Coinbase - FV Adjustment,,40.25,,Quarter end
"""
ZERO = """2025-09-01,QBO-900003,Account links,account,Trading Asset,0.00,,,Associated asset
2025-09-01,QBO-900003,Account links,account,Trading Liability,0.00,,,Associated liability
"""


def records(*names):
    return {name: dict(name=name, id=name, active=True) for name in names}


def references():
    return TransactionReferences(
        {**records("Chase Ink Unlimited", "Trading Asset", "Trading Liability"),
         **{r["id"]: dict(r, active=True) for r in ACCOUNTS},
         "child": dict(name="Crypto Spot:BTC - Coinbase - FV Adjustment", id="child", parent_id="cash", active=True)},
        {**records("Regulatory Filing Fees", "MTM Losses (Crypto)"), **{r["id"]: r for r in CATEGORIES}},
        records("Example Vendor"), {},
    )


def read(body):
    return read_csv_upload((HEADER + body).encode("utf-8-sig"), exact_columns=COLUMNS)


def existing(entries):
    return {entry["reference"]: [dict(entry, projection_kind="journal")] for entry in entries}


def test_example_reimport_conflicts_and_interleaved_order():
    rows = read(EXAMPLE)
    rows.insert(1, rows.pop(3))
    preview, entries = plan_journals(rows, "alpha", references(), {})
    first, second = preview.pop("journals")
    assert [line["row"] for line in first["postings"]] == [2, 4, 5]
    assert first["postings"][1] == dict(row=4, target="Regulatory Filing Fees", payee="Example Vendor")
    assert first["debits"] == first["credits"] == "250.00"
    assert second["debits"] == second["credits"] == "40.25"
    assert second["postings"][1]["target"] == "Cash › Crypto Spot:BTC - Coinbase - FV Adjustment"
    assert first["status"] == second["status"] == "ready"
    assert preview == dict(journal_count=2, total_rows=5, debits="290.25", credits="290.25",
                           duplicates=[], conflicts=[], missing_targets=[], errors=[], ready=2)
    assert entries[1]["postings"][1]["target_id"] == "child"
    assert [p["description"] for p in entries[0]["postings"]] == [
        "Card charge", "Registration, Delaware", "Registration, Connecticut"]
    assert entries[0]["postings"][1]["payee_id"] == "Example Vendor"
    stored = existing(entries)
    preview, pending = plan_journals(rows, "alpha", references(), stored)
    assert not pending and preview["duplicates"] == ["QBO-900001", "QBO-900002"]
    assert [item["status"] for item in preview["journals"]] == ["duplicate", "duplicate"]
    rows[2], rows[3] = rows[3], rows[2]
    changed, pending = plan_journals(rows, "alpha", references(), stored)
    assert not pending and "changed" in changed["errors"][0]
    assert [item["status"] for item in changed["journals"]] == ["blocked", "duplicate"]
    stored["QBO-900001"] *= 2
    stored["QBO-900002"] = [{"projection_kind": "simple"}]
    errors = plan_journals(rows, "alpha", references(), stored)[0]["errors"]
    assert "ambiguous" in errors[0] and "regular transaction" in errors[1]


def test_zero_only_and_mixed_export_reimport_and_statements():
    rows = read(ZERO.replace("Trading Asset", "Cash").replace("Trading Liability", "Debt") +
                "2025-09-02,QBO-4,Reverse,category,Sales,40.25,,,Refund\n"
                "2025-09-02,QBO-4,Reverse,account,Cash,,0.00,,Linked\n"
                "2025-09-02,QBO-4,Reverse,category,Office,,10.25,,Expense credit\n"
                "2025-09-02,QBO-4,Reverse,account,Capital,,30.00,,Capital\n")
    preview, entries = plan_journals(rows, "alpha", references(), {})
    assert preview["ready"] == 2 and preview["debits"] == preview["credits"] == "40.25"
    journals = [dict(entry, id=entry["entry_id"]) for entry in entries]
    data = prepare_financial_csv_exports(transactions=[], journals=journals, accounts=ACCOUNTS,
                                         categories=CATEGORIES, tags=[])["journals"]
    exported = csv_rows(data)[1]
    assert [(r["Position"], r["Debit"], r["Credit"]) for r in exported[:2]] == [
        ("1", "0.00", ""), ("2", "0.00", "")]
    assert exported[3]["Credit"] == "0.00" and exported[3]["Description"] == "Linked"
    projected = read_journal_csv(data)
    assert plan_journals(projected, "alpha", references(), existing(entries))[0]["duplicates"] == ["QBO-900003", "QBO-4"]
    replayed = plan_journals(projected, "beta", references(), {})[1]
    assert replayed[0]["entry_id"] != journals[0]["id"]
    for batch in [journals, [dict(entry, id=entry["entry_id"]) for entry in replayed]]:
        assert profit_and_loss([], journals=batch, categories=CATEGORIES) == dict(income=-40.25, expenses=-10.25, net=-30)
        sheet = balance_sheet(ACCOUNTS, [], journals=batch, categories=CATEGORIES)
        assert sheet["difference"] == 0 and sheet["current_earnings"] == -30


@pytest.mark.parametrize("changes,message", [
    ({"Account": "", "Debit": ""}, "Missing both"), ({"Debit": ""}, "exactly one"),
    ({"Credit": "0"}, "exactly one"), ({"Debit": "-1"}, "unsigned"), ({"Debit": "0.001"}, "unsigned"),
    ({"Account": "trading asset"}, "Missing account"), ({"Payee": "Absent"}, "Missing payee"),
    ({"Memo": "Changed"}, "agree"), ({"Date": "2026-02-01"}, "agree"), ({"Debit": "1"}, "balance"),
])
def test_blocking_error(changes, message):
    rows = read(ZERO)
    rows[1].update(changes)
    preview, pending = plan_journals(rows, "alpha", references(), {})
    assert not pending and preview["errors"][0].startswith("Row ") and message in preview["errors"][0]


def test_closed_period_blocks_new_journal_but_identical_history_is_read_only():
    rows = read(EXAMPLE)
    _, entries = plan_journals(rows, "alpha", references(), {})
    preview, pending = plan_journals(rows, "alpha", references(), existing(entries[:1]),
                                     closed_months={date(2025, 5, 1), date(2026, 3, 1)})
    assert not pending and preview["ready"] == 0
    assert [item["status"] for item in preview["journals"]] == ["duplicate", "blocked"]
    assert all(item["locked"] for item in preview["journals"])
    assert len(preview["errors"]) == 1 and "Row 5: accounting period is closed" in preview["errors"][0]


def test_upload_shape_and_capacity():
    line = ZERO.splitlines()[0] + "\n"
    for count in (21, 1000):
        preview, entries = plan_journals(read(line * count), "alpha", references(), {})
        assert preview["ready"] == 1 and len(entries[0]["postings"]) == count
        assert [posting["row"] for posting in preview["journals"][0]["postings"]] == list(range(2, count + 2))
    for data in [(HEADER + line * 1001).encode(), HEADER.replace("Date,Reference", "Reference,Date").encode(),
                 HEADER.encode() + b"\xff", (HEADER + "short,row").encode()]:
        with pytest.raises(StorageValidationError):
            read_csv_upload(data, exact_columns=COLUMNS)


def test_editor_zero_is_not_blank():
    line = dict(id="1", target_type="account", target_id="cash", debit=0, credit="")
    other = dict(line, id="2", debit="0.00")
    assert [p["side"] for p in normalize_journal_postings([line, other])] == ["Debit", "Debit"]
    for changes in [dict(credit=0), dict(debit=""), dict(debit="-1")]:
        with pytest.raises(JournalValidationError):
            normalize_journal_postings([{**line, **changes}, other])


def test_nested_paths_and_direct_plus_descendant_rollups():
    from tabula_rasa.hierarchy import hierarchy_paths, validate_hierarchy
    from tabula_rasa.ledger_reporting import category_activity_rollups
    from tabula_rasa.quickbooks_import import missing_references, normalize_rows

    accounts = [
        dict(id=str(i), name=name, parent_id=str(i - 1) if i else "", active=True,
             type="Other", classification="Asset", opening_balance="0")
        for i, name in enumerate(["Cash & Cash Equivalents", "Stablecoins", "USDC - Coinbase"])
    ]
    categories = [
        dict(id=str(i), name=name, parent_id=str(i - 1) if i else "", kind="Income")
        for i, name in enumerate(["Trading & Arbitrage Income", "Funding Fee Income", "Funding Fee Expense"])
    ]
    for rows, field in [(accounts, "classification"), (categories, "kind")]:
        validate_hierarchy(rows, compatibility_field=field, item_label=field)
        assert hierarchy_paths(rows, separator=":")["2"] == ":".join(row["name"] for row in rows)
    account = "Cash & Cash Equivalents:Stablecoins:USDC - Coinbase"
    category = "Trading & Arbitrage Income:Funding Fee Income:Funding Fee Expense"
    source = [{"Date": "2026-03-01", "Account": account, "Split": category, "Amount": "9.00"}]
    assert missing_references(source, accounts, categories) == ([], [])
    normalized, errors = normalize_rows(source, accounts, categories)
    assert not errors and normalized[0]["category_id"] == normalized[0]["account_id"] == "2"
    refs = TransactionReferences({r["id"]: r for r in accounts}, {r["id"]: r for r in categories}, {}, {})
    rows = read("".join(
        f"2026-03-01,QBO-5,,account,{name},{amount},,,\n"
        f"2026-03-01,QBO-5,,category,{target},,{amount},,\n"
        for name, target, amount in [(accounts[0]["name"], categories[0]["name"], 1),
                                     ("Stablecoins", "Funding Fee Income", 2), (account, category, 4)]))
    preview, entries = plan_journals(rows, "alpha", refs, {})
    assert not preview["errors"]
    journals = [dict(entries[0], id=entries[0]["entry_id"])]
    sheet = balance_sheet(accounts, [], journals=journals, categories=categories)
    assert sheet["total_assets"] == sheet["total_equity"] == 7 and sheet["difference"] == 0
    assert {r["id"]: r["rollup_balance"] for r in sheet["assets"]} == {"0": 7, "1": 6, "2": 4}
    activity = category_activity_rollups([], categories, kind="Income", journals=journals)
    assert [(r["layer"], r["rollup_total"]) for r in activity] == [(1, 7), (2, 6), (3, 4)]
    flat = dict(accounts[0], id="flat", name=account)
    refs.accounts["flat"] = flat
    assert "Ambiguous" in plan_journals(rows, "alpha", refs, {})[0]["errors"][0]
    assert "Ambiguous" in normalize_rows(source, [*accounts, flat], categories)[1][0]


def test_same_side_zero_example_and_missing_target_preview():
    rows = read_journal_csv((HEADER + ZERO).encode())
    preview, pending = plan_journals(rows, "alpha", references(), {})
    assert preview["journal_count"] == preview["ready"] == 1
    assert preview["debits"] == preview["credits"] == "0.00"
    assert [(p["position"], p["target_id"], p["side"], p["amount"], p["description"])
            for p in pending[0]["postings"]] == [
        (1, "Trading Asset", "Debit", "0.00", "Associated asset"),
        (2, "Trading Liability", "Debit", "0.00", "Associated liability"),
    ]
    stored = existing(pending)
    assert plan_journals(rows, "alpha", references(), stored)[0]["duplicates"] == ["QBO-900003"]
    rows[1].update(Debit="", Credit="0.00")
    assert plan_journals(rows, "alpha", references(), stored)[0]["conflicts"] == ["QBO-900003"]
    rows[1]["Account"] = "Missing bank"
    assert plan_journals(rows, "alpha", references(), {})[0]["missing_targets"] == ["account: Missing bank"]


@pytest.mark.parametrize("field", ["Memo", "Description", "Account", "Payee"])
def test_native_export_cannot_disambiguate_literal_apostrophes(field):
    import csv
    import io
    from tabula_rasa.application.financial_csv import JOURNAL_COLUMNS, spreadsheet_text

    def encode(columns, value):
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for position, row in enumerate(read(ZERO), 1):
            if "Entry ID" in columns:
                row.update({"Entry ID": "links", "Position": position})
            row[field] = value
            writer.writerow(row)
        return output.getvalue().encode()

    literal = "'=literal"
    assert spreadsheet_text(literal) == spreadsheet_text("=literal") == literal
    with pytest.raises(StorageValidationError, match=f"Row 2: ambiguous apostrophe in {field}"):
        read_journal_csv(encode(JOURNAL_COLUMNS, literal))
    assert read_journal_csv(encode(JOURNAL_COLUMNS, "'ordinary"))[0][field] == "'ordinary"
    assert read_journal_csv(encode(COLUMNS, literal))[0][field] == literal


def test_repeated_leaves_round_trip_and_roll_up_by_branch():
    from tabula_rasa.application.imports import TransactionImportContext, csv_transaction_inputs
    from tabula_rasa.ledger_reporting import category_activity_rollups

    accounts, categories = [], []
    for root in ("First", "Second"):
        for rows, fields, leaf in [
            (accounts, dict(type="Bank", classification="Asset", active=True, opening_balance="0"), "Cash"),
            (categories, dict(kind="Income"), "Sales"),
        ]:
            rows.extend([dict(fields, id=root, name=root),
                         dict(fields, id=root + leaf, name=leaf, parent_id=root)])
    refs = TransactionReferences({r["id"]: r for r in accounts}, {r["id"]: r for r in categories}, {}, {})
    rows = read("".join(
        f"2026-03-01,QBO-7,,account,{root}:Cash,{amount},,,\n"
        f"2026-03-01,QBO-7,,category,{root}:Sales,,{amount},,\n"
        for root, amount in [("First", 2), ("Second", 5)]))
    preview, entries = plan_journals(rows, "alpha", refs, {})
    assert not preview["errors"]
    journal = dict(entries[0], id=entries[0]["entry_id"])
    transactions = [dict(id=root, txn_date="2026-03-01", kind="Income", account_id=root+"Cash",
                         category_id=root+"Sales", amount="1.00") for root in ("First", "Second")]
    exports = prepare_financial_csv_exports(transactions=transactions, journals=[journal],
                                            accounts=accounts, categories=categories, tags=[])
    inputs = csv_transaction_inputs(csv_rows(exports["transactions"])[1],
                                    TransactionImportContext(accounts, categories, [], []))
    assert [(i["account_id"], i["category_id"]) for i in inputs] == [
        ("FirstCash", "FirstSales"), ("SecondCash", "SecondSales")]
    check, replay = plan_journals(read_journal_csv(exports["journals"]), "alpha", refs, {})
    assert not check["errors"] and replay == entries
    sheet = balance_sheet(accounts, [], journals=[journal], categories=categories)
    assert sheet["difference"] == 0
    assert {r["id"]: r["rollup_balance"] for r in sheet["assets"]} == {
        "First": 2, "FirstCash": 2, "Second": 5, "SecondCash": 5}
    activity = category_activity_rollups([], categories, kind="Income", journals=[journal])
    assert {r["id"]: r["rollup_total"] for r in activity if r["layer"] == 1} == {"First": 2, "Second": 5}
    rows[0]["Account"] = "Cash"
    assert "Ambiguous" in plan_journals(rows, "alpha", refs, {})[0]["errors"][0]
