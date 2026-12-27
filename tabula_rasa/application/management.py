"""Posted earnings, capital roll-forward and independent clearing control."""

from collections import Counter, defaultdict
from decimal import Decimal
from typing import Literal, get_args

from tabula_rasa.accounting_postings import accounting_postings
from tabula_rasa.hierarchy import ancestor_ids, hierarchy_paths, ordered_hierarchy
from tabula_rasa.ledger_reporting import rollup_account_values

from .reporting import _calculation_context, calculation_records

Purpose = Literal[
    "Realized", "Unrealized", "Contribution", "Distribution", "Transfer",
    "Realized allocation", "Unrealized allocation", "Special allocation",
    "Offset", "Closing", "Other",
]
ALLOCATIONS = {"Realized allocation", "Unrealized allocation", "Special allocation"}
CATEGORY_ROLES = {"Realized", "Unrealized", "Offset", "Closing"}
ZERO = Decimal("0.00")


def _chart(rows):
    paths = hierarchy_paths(rows)
    return {row["id"]: {**row, "path": paths[row["id"]]} for row in ordered_hierarchy(
        rows, group_field="kind", group_order=("Income", "Expense")
    )}


def management_report(snapshot, rules, periods):
    """Apply identical mappings and category selection to both inclusive windows."""
    with _calculation_context(snapshot):
        accounts, categories, transactions, journals = calculation_records(snapshot)
        capital = _chart([x for x in accounts if x["classification"] == "Equity"])
        chart = _chart(categories)
        targets = {}
        for prefix, records in (("category", chart), ("account", capital)):
            for key, row in records.items():
                targets[f"{prefix}:{key}"] = row["path"]
        included, excluded = set(rules["include"]), set(rules["exclude"])
        visible = set()
        for key in chart:
            path = {key, *ancestor_ids(key, chart)}
            if not path & excluded and (not included or path & included):
                visible.add(key)

        sources = {(kind, row.id): row for kind, group in (
            ("transaction", snapshot.transactions), ("journal", snapshot.journals)
        ) for row in group}
        roles = rules["roles"]
        stale = (included | excluded) - chart.keys()
        known = set(targets)
        lines = []
        for posting in accounting_postings(transactions, journals, categories):
            category = posting["target_type"] == "category"
            key = posting["target_id"]
            if not category and key not in capital:
                continue
            target = f"{posting['target_type']}:{key}"
            kind, entry = posting["entry_type"], posting["parent_entry_id"]
            source = sources[kind, entry]
            revision = getattr(source, "updated_at", "")
            line = f"{kind}:{revision}:{len(entry)}:{entry}:{posting['id']}:{target}"
            known.add(line)
            role = roles.get(line, roles.get(target))
            if category and role and role not in CATEGORY_ROLES:
                stale.add(line)
                role = None
            signed = posting["amount"] if posting["side"] == "Credit" else -posting["amount"]
            lines.append(dict(
                line=line, target=target, key=key, category=category, date=source.date,
                source=entry, kind=kind, reference=source.reference,
                description=posting.get("description") or source.description,
                role=role or ("Realized" if category else "Other"),
                unmapped=not role and (kind == "journal" or not category),
                amount=signed, selected=not category or key in visible,
            ))
        return dict(
            stale=bool(stale or roles.keys() - known),
            targets=[dict(id=key, name=name) for key, name in targets.items()],
            periods=[_period(lines, capital, chart, roles, start, end) for start, end in periods],
        )


def _period(lines, capital, chart, roles, start, end):
    movements = {key: Counter(Opening=-row["opening_balance"]) for key, row in capital.items()}
    opening = sum((-row["opening_balance"] for key, row in capital.items()
                   if roles.get(f"account:{key}") in ("Offset", "Closing")), ZERO)
    totals = Counter({"Opening": opening, "Ledger residual": opening})
    direct = defaultdict(Counter)
    checks = defaultdict(Counter)
    detail = []
    for line in lines:
        if end and line["date"] > end:
            continue
        prior = bool(start and line["date"] < start)
        key, role, value = line["key"], line["role"], line["amount"]
        category = line["category"]
        check = checks[line["kind"], line["source"]]
        if not category:
            movements[key]["Opening" if prior else role] += value
        if role in ALLOCATIONS or role == "Offset":
            check["Allocation"] += value
        elif role in ("Closing", "Transfer"):
            check[role] += value

        # Compare the partner-side equation with posted P&L plus non-partner
        # equity movements. Historical imbalances stay visible across periods.
        performance = role in ("Realized", "Unrealized")
        if category or role in ("Offset", "Closing") or performance:
            totals["Ledger residual"] += value
        if prior:
            if performance or role in ALLOCATIONS:
                totals["Opening"] += value if performance else -value
            continue
        if category:
            totals["Ledger"] += value
            direct[key]["Ledger"] += value
            if line["selected"]:
                totals["Selected"] += value
                direct[key]["Selected"] += value
        if performance:
            totals["Economic"] += value
            totals[role] += value
            if line["selected"]:
                totals["Selected economic"] += value
                totals["Selected " + role.lower()] += value
                if category:
                    direct[key]["Economic"] += value
                    direct[key][role] += value
        elif role in ALLOCATIONS:
            totals["Allocated"] += value
        detail.append(line)

    totals["Closing"] = totals["Opening"] + totals["Economic"] - totals["Allocated"]
    totals["Difference"] = totals["Closing"] - totals["Ledger residual"]
    totals["Excluded"] = totals["Ledger"] - totals["Selected"]
    issues = []
    for line in lines:
        if end and line["date"] > end:
            continue
        check = checks[line["kind"], line["source"]]
        reasons = [label for label, amount in check.items() if amount]
        if line["unmapped"]:
            reasons.append("Unmapped")
        if reasons:
            issues.append(dict(**line, warning=", ".join(reasons)))

    def amounts(values, fields):
        return {field: values.get(field, ZERO) for field in fields}

    fields = ["Ledger", "Selected", "Realized", "Unrealized", "Economic"]
    rollups = {field: rollup_account_values(chart.values(), {
        key: row[field] for key, row in direct.items()
    }) for field in fields}
    categories = [dict(id=key, name=row["path"], direct=amounts(direct[key], fields),
                       subtotal={field: rollups[field][key] for field in fields})
                  for key, row in chart.items()]
    equity = []
    aggregate = Counter()
    for key, row in capital.items():
        values = movements[key]
        values["Ending"] = sum(values.values(), ZERO)
        aggregate.update(values)
    columns = ["Opening", *get_args(Purpose), "Ending"]
    grouped = {key: Counter(values) for key, values in movements.items()}
    parents = set()
    for key, values in movements.items():
        for parent in ancestor_ids(key, capital):
            parents.add(parent)
            grouped[parent].update(values)
    for key, row in capital.items():
        equity.append(dict(id=key, name=row["path"], values=amounts(movements[key], columns),
                           subtotal=amounts(grouped[key], columns) if key in parents else None))
    return dict(
        totals=amounts(totals, [
            "Ledger", "Selected", "Excluded", "Selected realized", "Selected unrealized",
            "Selected economic", "Opening", "Realized", "Unrealized", "Economic",
            "Allocated", "Closing", "Ledger residual", "Difference",
        ]),
        categories=categories, equity=equity, aggregate=amounts(aggregate, columns),
        detail=detail, issues=issues,
    )
