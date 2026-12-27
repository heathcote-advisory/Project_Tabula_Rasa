"""Resolve a complete journal file against one business snapshot."""

from collections import defaultdict
from datetime import date
from decimal import Decimal, localcontext
import re
from uuid import NAMESPACE_URL, uuid5

from .import_files import read_csv_upload
from tabula_rasa.errors import StorageValidationError
from tabula_rasa.hierarchy import hierarchy_paths, import_index
from tabula_rasa.journal import prepare_journal_postings
from tabula_rasa.reference_data import as_bool

COLUMNS = "Date,Reference,Memo,Account type,Account,Debit,Credit,Payee,Description".split(",")


def read_journal_csv(content):
    from .financial_csv import JOURNAL_COLUMNS, spreadsheet_text

    rows = read_csv_upload(content, exact_columns=COLUMNS, export_columns=JOURNAL_COLUMNS)
    if rows and "Entry ID" in rows[0]:
        # A native export contains ledger-local IDs. Never use them as write targets.
        groups = {}
        for number, row in enumerate(rows, 2):
            identity, position = groups.get(row["Reference"], (row["Entry ID"], 0))
            if not identity or row["Entry ID"] != identity or row["Position"] != str(position + 1):
                raise StorageValidationError(f"Row {number}: ambiguous entry or out-of-order export.")
            groups[row["Reference"]] = identity, position + 1
            for key in ("Memo", "Account", "Description", "Payee"):
                value = row[key]
                if value.startswith("'") and spreadsheet_text(value[1:]) == value:
                    # Spreadsheet protection and a literal apostrophe produce identical bytes.
                    raise StorageValidationError(
                        f"Row {number}: ambiguous apostrophe in {key}. "
                        "Verify the original text and use the nine-column journal CSV."
                    )
        return [{key: row[key] for key in COLUMNS} for row in rows]
    return rows


def journal_identity(scope, reference):
    return uuid5(NAMESPACE_URL, f"tabula-rasa/{scope}/journal/{reference}")


def _resolve(index, kind, name, missing):
    if name not in index:
        missing.setdefault(f"{kind}: {name}", None)
        raise ValueError(f"Missing {kind}. Use an exact stored name in this business.")
    record = index[name]
    if record is None:
        raise ValueError(f"Ambiguous {kind} name. Supply a unique full path.")
    if kind != "category" and not as_bool(record["active"], "Active"):
        raise ValueError(f"Inactive {kind}.")
    return record["id"]


def _money(value):
    if not value:
        return Decimal(0)
    if not re.fullmatch(r"[0-9]{1,26}(?:\.[0-9]{1,2})?", value):
        raise ValueError("Use unsigned amounts with at most two decimal places.")
    return Decimal(value)


def _same(entry, current):
    keys = ("target_type", "target_id", "side", "amount", "payee_id", "description")
    return (entry["txn_date"] == current["txn_date"]
            and entry["description"] == current["description"]
            and [[line[k] for k in keys] for line in entry["postings"]]
            == [[line[k] for k in keys] for line in current["postings"]])


def plan_journals(rows, scope, refs, existing, *, closed_months=()):
    """Return preview and complete candidates. Any error blocks the entire batch."""
    with localcontext() as context:
        context.prec = 32  # 1,000 numeric(28,2) values
        return _plan(rows, scope, refs, existing, closed_months)


def _plan(rows, scope, refs, existing, closed_months):
    paths = {"account": hierarchy_paths(refs.accounts.values()), "category": hierarchy_paths(refs.categories.values())}
    journals = []
    targets = {"account": import_index(refs.accounts.values(), str), "category": import_index(refs.categories.values(), str)}
    payees = import_index(refs.payees.values(), str, root_paths=False)
    errors, duplicates, pending = [], [], []
    missing, conflicts = {}, []
    groups = defaultdict(list)
    debit = credit = Decimal(0)
    if not rows:
        errors.append("Include at least one complete journal.")
    for number, row in enumerate(rows, 2):
        groups[row["Reference"]].append((number, row))

    for reference, group in groups.items():
        first_number, first = group[0]
        start = len(errors)
        identity = journal_identity(scope, reference)
        lines = []
        journal = dict(reference=reference, status="blocked", locked=False, postings=[])
        journals.append(journal)
        group_debit = group_credit = Decimal(0)
        if not re.fullmatch(r"QBO-[0-9]+", reference):
            errors.append(f"Row {first_number}: expected QBO- followed by a numeric transaction ID.")
        for number, row in group:
            posting = dict(row=number, target="", payee="")
            journal["postings"].append(posting)
            try:
                if any("\x00" in cell for cell in row.values()):
                    raise ValueError("Remove null characters.")
                if not any(row[k] for k in ("Account", "Debit", "Credit")):
                    raise ValueError("Missing both account and amount.")
                if (row["Date"], row["Memo"]) != (first["Date"], first["Memo"]):
                    raise ValueError(f"Date and Memo must agree with row {first_number}.")
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", row["Date"]):
                    raise ValueError("Expected YYYY-MM-DD.")
                try:
                    month = date.fromisoformat(row["Date"]).replace(day=1)
                    journal["locked"] = month in closed_months
                except ValueError:
                    raise ValueError("Invalid calendar date.") from None
                dr, cr = _money(row["Debit"]), _money(row["Credit"])
                group_debit += dr
                group_credit += cr
                if bool(row["Debit"]) == bool(row["Credit"]):
                    raise ValueError("Enter exactly one debit or credit, including explicit zero.")
                kind = row["Account type"]
                if kind not in targets:
                    raise ValueError("Account type must be account or category.")
                target_id = _resolve(targets[kind], kind, row["Account"], missing)
                posting["target"] = paths[kind][target_id]
                payee_id = _resolve(payees, "payee", row["Payee"], missing) if row["Payee"] else ""
                if payee_id:
                    posting["payee"] = refs.payees[payee_id]["name"]
                lines.append(dict(
                    id=str(uuid5(identity, str(len(lines)))), target_type=kind,
                    target_id=target_id, payee_id=payee_id,
                    side="Debit" if row["Debit"] else "Credit", amount=dr + cr, description=row["Description"],
                ))
            except ValueError as error:
                errors.append(f"Row {number}: {error}")
        journal.update(debits=format(group_debit, ".2f"), credits=format(group_credit, ".2f"))
        debit += group_debit
        credit += group_credit
        matches = existing.get(reference, [])
        before_match = len(errors)
        if len(matches) > 1:
            errors.append(f"Row {first_number}: ambiguous reference, multiple ledger entries match.")
        elif matches and matches[0].get("reference", reference) != reference:
            errors.append(f"Row {first_number}: an imported journal's reference has changed.")
        elif matches and matches[0]["projection_kind"] != "journal":
            errors.append(f"Row {first_number}: reference conflicts with a regular transaction.")
        if len(errors) != before_match:
            conflicts.append(reference)
        if len(errors) != start:
            continue
        try:
            postings = prepare_journal_postings(str(identity), lines, accounts=refs.accounts,
                                                categories=refs.categories, payees=refs.payees)
        except StorageValidationError as error:
            errors.append(f"Row {first_number}: {error}")
            continue
        entry = dict(entry_id=str(identity), txn_date=first["Date"], description=first["Memo"].strip(),
                     reference=reference, postings=postings)
        if matches and _same(entry, matches[0]):
            journal["status"] = "duplicate"
            duplicates.append(reference)
        elif matches:
            conflicts.append(reference)
            errors.append(f"Row {first_number}: reference conflicts with a changed journal.")
        elif journal["locked"]:
            errors.append(f"Row {first_number}: accounting period is closed. Review the date or contact the bookkeeper.")
        else:
            journal["status"] = "ready"
            pending.append(entry)

    return dict(journals=journals, journal_count=len(groups), total_rows=len(rows), ready=len(pending),
                debits=format(debit, ".2f"), credits=format(credit, ".2f"),
                duplicates=duplicates, conflicts=conflicts, missing_targets=list(missing), errors=errors), pending
