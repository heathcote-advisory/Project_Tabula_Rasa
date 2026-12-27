from datetime import date
from decimal import Decimal as D

from tabula_rasa.application.management import management_report
from tabula_rasa.application.reporting import ReportingService
from tabula_rasa.application.reporting_contracts import (
    LedgerJournal, LedgerPosting, LedgerSnapshot, LedgerTransaction,
    ReportingAccount, ReportingCategory,
)

Q1 = (date(2026, 1, 1), date(2026, 3, 31))
Q2 = (date(2026, 4, 1), date(2026, 6, 30))
ROLES = {
    "category:gain": "Realized", "category:loss": "Unrealized",
    "category:clear": "Offset", "account:reserve": "Offset",
    "account:a": "Realized allocation", "account:b": "Realized allocation",
}


def journal(identity, day, *lines):
    assert sum(amount for _, amount in lines) == 0
    return LedgerJournal(identity, day, tuple(
        LedgerPosting(str(i), "category" if key in {"gain", "loss", "clear"} else "account",
                      key, "Credit" if amount > 0 else "Debit", D(abs(amount)), i)
        for i, (key, amount) in enumerate(lines)
    ))


def books(*journals):
    return LedgerSnapshot(
        accounts=tuple(ReportingAccount(key, key, "Equity", "Equity", D(0), True,
                                        "owners" if key in ("a", "b") else "")
                       for key in ("owners", "a", "b", "reserve")) + (
            ReportingAccount("cash", "cash", "Bank", "Asset", D(0), True),),
        categories=(ReportingCategory("parent", "Parent", "Income"),
                    ReportingCategory("sub", "Sub", "Income", "parent"),
                    ReportingCategory("gain", "Gain", "Income", "sub"),
                    ReportingCategory("loss", "Loss", "Expense"),
                    ReportingCategory("clear", "Clear", "Expense")),
        journals=journals,
    )


def run(snapshot, roles=ROLES, include=(), exclude=()):
    return management_report(snapshot, dict(roles=roles, include=include, exclude=exclude), [Q1, Q2])["periods"]


def test_profit_loss_and_capital_before_and_after_allocation_with_nested_filters():
    event = journal("event", Q1[0], ("gain", 25000), ("loss", -15000), ("cash", -10000))
    before = books(event)
    after = books(event, journal("allocation", Q1[1], ("a", 6000), ("b", 4000), ("reserve", -10000)))
    service = ReportingService(None)
    for snapshot in [before, after]:
        report = run(snapshot)[0]
        assert report["totals"]["Realized"] == 25000
        assert report["totals"]["Economic"] == 10000
        assert report["totals"]["Difference"] == 0
        assert not report["issues"]
        sheet = service.balance_sheet(snapshot, decimal_values=True)
        assert sheet["total_equity"] == 10000
        assert {r["id"]: r["values"]["Ending"] for r in report["equity"]} == {
            row["id"]: row["direct_balance"] for row in sheet["equity"]}
    assert report["totals"]["Closing"] == 0
    assert report["equity"][0]["subtotal"]["Ending"] == 10000
    assert [r["values"]["Ending"] for r in report["equity"] if r["id"] in ("a", "b")] == [6000, 4000]
    filtered = run(after, include=["parent"])[0]
    assert filtered["categories"][0]["subtotal"]["Selected"] == 25000
    assert filtered["totals"]["Excluded"] == -15000
    assert run(after, include=["gain"], exclude=["sub"])[0]["totals"]["Selected"] == 0


def test_legacy_special_loss_reversal_and_later_equity_only_allocation():
    snapshot = books(
        journal("mixed", Q1[1], ("loss", -15), ("cash", 15), ("a", -10), ("clear", 10)),
        journal("catchup", Q2[0], ("b", -5), ("reserve", 5)),
        journal("reverse", Q2[1], ("loss", 15), ("cash", -15)),
    )
    first, second = run(snapshot, {**ROLES, "account:a": "Special allocation"})
    assert first["totals"]["Economic"] == -15
    assert first["totals"]["Ledger"] == -5
    assert first["totals"]["Closing"] == second["totals"]["Opening"] == -5
    assert second["totals"]["Economic"] == second["totals"]["Closing"] == 15
    assert second["totals"]["Allocated"] == -5
    assert first["totals"]["Difference"] == second["totals"]["Difference"] == 0
    assert not first["issues"] and not second["issues"]


def test_year_end_close_preserves_loss_until_assigned_and_flags_missing_partner():
    snapshot = books(
        journal("loss", date(2025, 12, 30), ("loss", -5), ("cash", 5)),
        journal("close", date(2025, 12, 31), ("clear", 5), ("reserve", -5)),
        journal("assign", Q2[0], ("reserve", 5), ("a", -5)),
    )
    roles = {**ROLES, "category:clear": "Closing"}
    close = next(row for row in run(snapshot, roles)[0]["issues"]
                 if row["source"] == "close" and not row["category"])
    roles[close["line"]] = "Closing"
    first, second = run(snapshot, roles)
    assert first["totals"]["Closing"] == second["totals"]["Opening"] == -5
    assert second["totals"]["Closing"] == second["totals"]["Economic"] == 0
    assert not first["issues"] and not second["issues"]
    del roles["account:a"]
    broken = run(snapshot, roles)[1]
    assert broken["totals"]["Difference"] == -5
    assert {line["source"] for line in broken["issues"]} == {"assign"}


def test_transfer_is_effective_only_on_posting_date_and_unmapped_lines_are_visible():
    snapshot = books(journal("move", Q2[0], ("a", -10), ("b", 10)))
    unmapped = run(snapshot, {})[1]
    assert len(unmapped["issues"]) == 2
    overrides = {line["line"]: "Transfer" for line in unmapped["detail"]}
    first, second = run(snapshot, {**ROLES, **overrides})
    assert not first["detail"] and not second["issues"]
    assert [row["values"]["Transfer"] for row in second["equity"] if row["id"] in ("a", "b")] == [-10, 10]
    assert second["aggregate"]["Transfer"] == second["totals"]["Economic"] == 0
    assert second["aggregate"]["Contribution"] == second["aggregate"]["Distribution"] == 0


def test_simple_entries_keep_cents_and_exclude_transfers():
    snapshot = LedgerSnapshot(categories=books().categories, transactions=(
        LedgerTransaction("sale", Q1[0], "Income", D("8.04"), "cash", category_id="gain"),
        LedgerTransaction("fee", Q1[1], "Expense", D("0.05"), "cash", category_id="clear"),
        LedgerTransaction("move", Q1[0], "Transfer", D("100"), "cash", "bank"),
    ))
    result = run(snapshot, {})[0]
    assert result["totals"]["Economic"] == D("7.99")
    assert len(result["detail"]) == 2
