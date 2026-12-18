"""Canonical source relationships shared by secondary accounting adapters."""

from sqlalchemy import text

from tabula_rasa.errors import StorageConflictError
from tabula_rasa.ledger_validation import validate_recurring_provenance, iso_date
from tabula_rasa.reference_data import normalize_tag_ids
from tabula_rasa.transaction import RECURRING_FIELDS
from .concurrency import check_baseline
from .documents import receipt_reference
from .repository import insert
from .snapshots import check_expected_snapshot


def occurrence_fields(row):
    values = [row['schedule_id'], row['scheduled_date'].isoformat(), row['source_kind'],
              row['occurrence_type']] if row else ['', '', '', '']
    return dict(zip(RECURRING_FIELDS, values))


def write_occurrence(connection, scope, data, *, entry_id=None, source_id=None):
    validate_recurring_provenance(data, 'Recurring occurrence')
    insert(connection, 'recurring_occurrences', {
        'entity_id': scope, 'schedule_id': data['recurring_schedule_id'],
        'scheduled_date': iso_date(data['recurring_scheduled_date']),
        'source_kind': data['recurring_source_kind'], 'occurrence_type': data['recurring_occurrence_type'],
        'entry_id': entry_id, 'mixed_use_source_id': source_id,
    })


def tags_by_owner(connection, scope, table, column, identities):
    if not identities:
        return {}
    fields = {identity: {'tag_ids': [], 'tags': []} for identity in identities}
    for owner, tag_id, name in connection.execute(text(
        f'SELECT l.{column},t.id,t.name FROM {table} l JOIN tags t ON t.entity_id=l.entity_id AND t.id=l.tag_id '
        f'WHERE l.entity_id=:scope AND l.{column}=ANY(:ids) ORDER BY t.id'
    ), {'scope': scope, 'ids': identities}):
        fields[owner]['tag_ids'].append(tag_id)
        fields[owner]['tags'].append(name)
    return fields


def tag_fields(connection, scope, table, column, identity):
    return tags_by_owner(connection, scope, table, column, [identity])[identity]


def expense_fields(connection, scope, identities, *, mixed):
    """Tags, occurrence provenance and ordered receipts belong to the source for mixed expenses."""
    if not identities:
        return {}
    table, owner = ('mixed_use_tags', 'source_id') if mixed else ('entry_tags', 'entry_id')
    fields = tags_by_owner(connection, scope, table, owner, identities)
    column = 'mixed_use_source_id' if mixed else 'entry_id'
    params = {'scope': scope, 'ids': identities}
    for values in fields.values():
        values.update(occurrence_fields(None), receipt_references=[])
    for row in connection.execute(text(
        f'SELECT * FROM recurring_occurrences WHERE entity_id=:scope AND {column}=ANY(:ids)'
    ), params).mappings():
        fields[row[column]].update(occurrence_fields(row))
    for doc in connection.execute(text(
        f'SELECT l.{column} AS owner_id,d.* FROM document_links l '
        'JOIN documents d ON d.entity_id=l.entity_id AND d.id=l.document_id '
        f'WHERE l.entity_id=:scope AND l.{column}=ANY(:ids) ORDER BY l.position'
    ), params).mappings():
        fields[doc['owner_id']]['receipt_references'].append(receipt_reference(doc))
    return fields


def payee_names(connection, scope, rows):
    ids = list({row['payee_id'] for row in rows if row['payee_id']})
    if not ids:
        return {}
    return dict(connection.execute(text(
        'SELECT id,name FROM payees WHERE entity_id=:scope AND id=ANY(:ids)'
    ), {'scope': scope, 'ids': ids}).all())


def write_tags(connection, scope, table, column, identity, tags):
    current = set(connection.scalars(text(
        f'SELECT tag_id FROM {table} WHERE entity_id=:scope AND {column}=:id'
    ), {'scope': scope, 'id': identity}))
    wanted = set(normalize_tag_ids(tags))
    for tag in sorted(current - wanted):
        connection.execute(text(f'DELETE FROM {table} WHERE entity_id=:scope AND {column}=:id AND tag_id=:tag'),
                           {'scope': scope, 'id': identity, 'tag': tag})
    for tag in sorted(wanted - current):
        insert(connection, table, {'entity_id': scope, column: identity, 'tag_id': tag})


def check_occurrence_schedule(repository, connection, identity, expected=None):
    """References acquire this schedule root in the shared order before checking."""
    from .recurring_jobs import check_generation_authority
    check_generation_authority(connection, repository.entity_id)
    row = repository.get_row(connection, 'recurring_schedules', identity)
    if expected is not None:
        if expected.get('id') != identity:
            raise StorageConflictError('The occurrence schedule changed; reconcile again.')
        check_baseline(repository.key('recurring_schedules', identity), row, expected.get('baseline'))
    if row['status'] != 'active':
        raise StorageConflictError('The occurrence schedule is no longer active; reconcile again.')


def confirm_occurrence(current, prepared):
    """Confirm committed business facts and provenance, retaining stored timestamps."""
    expected = {key: value for key, value in prepared.items()
                if key not in {'created_at', 'updated_at', 'baseline', 'payee', 'tags'}}
    if set(expected) - set(current):
        raise StorageConflictError('The existing occurrence does not match the requested record.')
    check_expected_snapshot(current, expected)
    return current
