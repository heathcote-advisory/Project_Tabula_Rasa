"""Shared validation for the ledger's item hierarchies."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


ACCOUNT_CLASSIFICATION_ORDER = ("Asset", "Liability", "Equity")


class HierarchyValidationError(ValueError):
    """Raised when a complete account or category hierarchy is invalid."""


def _item_id(item: Mapping[str, Any]) -> str:
    return str(item.get("id") or "").strip()


def _parent_id(item: Mapping[str, Any]) -> str:
    value = item.get("parent_id")
    return str(value).strip() if value else ""


def ancestor_ids(item_id, by_id, *, strict=False):
    """Nearest first. Reports keep malformed cyclic rows visible as standalone items."""
    visited = {item_id}
    result = []
    while item_id in by_id:
        item_id = _parent_id(by_id[item_id])
        if not item_id or item_id not in by_id:
            break
        if item_id in visited:
            if strict:
                raise HierarchyValidationError("Hierarchy contains a cycle")
            return []
        visited.add(item_id)
        result.append(item_id)
    return result


def hierarchy_paths(items: Iterable[Mapping[str, Any]], *, separator=" › ") -> dict[str, str]:
    """Return complete paths without modifying stored names."""
    by_id = {_item_id(item): item for item in items}
    paths = {}
    for identity in by_id:
        names = [by_id[key].get("name") for key in (identity, *ancestor_ids(identity, by_id))]
        paths[identity] = separator.join(str(name) for name in reversed(names) if name)
    return paths


def import_names(items, *, root_paths=True):
    """Yield literal names and full paths, retaining collisions for the caller."""
    records = list(items)
    display = hierarchy_paths(records)
    qbo = hierarchy_paths(records, separator=":")
    ascii_paths = hierarchy_paths(records, separator=" > ")
    for item in records:
        identity = _item_id(item)
        names = [item["name"]]
        if identity and _parent_id(item):
            names.extend([display[identity], qbo[identity], ascii_paths[identity]])
        elif identity and root_paths:
            names.append("> " + item["name"])
        for name in dict.fromkeys(names):
            yield name, item


def import_index(items, normalize, *, categories=False, root_paths=True):
    """Keep ambiguous paths in the index so they cannot trigger auto-creation."""
    index = {}
    for name, item in import_names(items, root_paths=root_paths):
        key = normalize(name)
        if categories:
            key = (key, str(item["kind"]).strip().title())
        if key in index and index[key] is not item:
            index[key] = None
        else:
            index[key] = item
    return index


def ordered_hierarchy(
    items: Iterable[Mapping[str, Any]],
    *,
    group_field: str | None = None,
    group_order: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Order parents before all their descendants.

    When ``group_field`` and ``group_order`` are supplied, roots are grouped
    in the requested order before their names are compared. Children remain
    directly below their parent, matching the hierarchy table presentation.
    """
    records = [dict(item) for item in items]
    item_ids = {_item_id(item) for item in records}
    group_ranks = {
        str(value).casefold(): rank for rank, value in enumerate(group_order)
    }

    def sort_key(item: Mapping[str, Any]) -> tuple[int, str]:
        group_rank = (
            group_ranks.get(str(item.get(group_field) or "").casefold(), len(group_ranks))
            if group_field
            else 0
        )
        return group_rank, str(item.get("name") or "").casefold()

    children: dict[str, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for item in records:
        parent_id = _parent_id(item)
        if parent_id and parent_id in item_ids:
            children.setdefault(parent_id, []).append(item)
        else:
            roots.append(item)
    ordered: list[dict[str, Any]] = []
    visited: set[str] = set()
    stack = sorted(roots, key=sort_key, reverse=True)
    while stack:
        item = stack.pop()
        ordered.append(item)
        visited.add(_item_id(item))
        # Expand each bucket once even when malformed input repeats a parent ID.
        stack.extend(sorted(children.pop(_item_id(item), []), key=sort_key, reverse=True))
    ordered.extend(
        sorted(
            (
                item
                for item in records
                if _item_id(item) not in visited
            ),
            key=sort_key,
        )
    )
    return ordered


def ordered_accounts(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Order accounts by classification, then by parent and account name."""
    return ordered_hierarchy(
        items,
        group_field="classification",
        group_order=ACCOUNT_CLASSIFICATION_ORDER,
    )


def ordered_categories(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Order categories by parent and category name."""
    return ordered_hierarchy(items)


def eligible_parent_ids(
    items: Iterable[Mapping[str, Any]],
    *,
    compatibility_field: str,
    compatibility_value: str,
    item_id: str = "",
) -> list[str]:
    """Return eligible parents for a create or edit form."""
    parent_ids = []
    normalized_item_id = item_id.strip()
    records = ordered_hierarchy(items)
    by_id = {_item_id(item): item for item in records}
    for item in records:
        candidate_id = _item_id(item)
        if (
            candidate_id
            and normalized_item_id not in ancestor_ids(candidate_id, by_id)
            and candidate_id != normalized_item_id
            and item.get(compatibility_field) == compatibility_value
        ):
            parent_ids.append(candidate_id)
    return parent_ids


def has_hierarchy_children(
    items: Iterable[Mapping[str, Any]], item_id: str
) -> bool:
    """Return whether any item references the normalized parent ID."""
    return any(_parent_id(item) == item_id for item in items)


def validate_hierarchy(
    items: Iterable[Mapping[str, Any]],
    *,
    compatibility_field: str,
    item_label: str,
) -> None:
    """Validate stable parent IDs, compatibility, and absence of cycles."""
    records = [dict(item) for item in items]
    ids = [_item_id(item).strip() for item in records]
    if any(not item_id for item_id in ids) or len(ids) != len(set(ids)):
        raise HierarchyValidationError(
            f"{item_label} IDs must be present and unique"
        )

    by_id = dict(zip(ids, records))
    for item_id, item in by_id.items():
        parent_id = _parent_id(item)
        if not parent_id:
            continue
        if parent_id == item_id:
            raise HierarchyValidationError(
                f"A {item_label.lower()} cannot be its own parent"
            )
        parent = by_id.get(parent_id)
        if parent is None:
            raise HierarchyValidationError(
                f"{item_label} parent does not exist"
            )
        ancestor_ids(item_id, by_id, strict=True)
        if item.get(compatibility_field) != parent.get(compatibility_field):
            raise HierarchyValidationError(
                f"{item_label} parent must have the same "
                f"{compatibility_field.replace('_', ' ')}"
            )
