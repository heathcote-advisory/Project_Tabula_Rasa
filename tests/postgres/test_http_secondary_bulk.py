"""Atomic mileage and mixed-use batch commands through selected-business HTTP."""

from dataclasses import replace
from unittest.mock import patch

import pytest
from sqlalchemy import text

from tabula_rasa.errors import StorageError
from tabula_rasa.infrastructure.postgres.mixed_use import PostgresMixedUseRepository
from tests.postgres.secondary_support import document, mixed
from tests.postgres.test_http_baselines import HEADERS, PREFIX, commercial as commercial, snapshot
from tests.postgres.test_http_mileage_documents import TRIP


def selection(rows):
    return {'record_ids': [row['id'] for row in rows],
            'expected': [{key: row[key] for key in ('id', 'baseline')} for row in rows]}


def batch(client, resource, action, rows, *, changes=None, prefix=PREFIX):
    payload = selection(rows)
    if changes is not None:
        payload['changes'] = changes
    return client.post(prefix + resource + '/bulk/' + action, headers=HEADERS, json=payload)


def test_mileage_updates_only_requested_fields_and_deletes_the_fresh_selection(database, commercial):
    alpha, beta, (client, _), ids = commercial
    first = alpha.mileage.create_trip(**TRIP, tag_ids=[ids['tags']]).as_record()
    second = alpha.mileage.create_trip(**{**TRIP, 'miles': '5.2', 'destination': 'Other stop'}).as_record()
    rows = [first, second]
    foreign_vehicle = beta.vehicles.create('Other business van')
    before = snapshot(database)
    no_op = batch(client, 'mileage', 'update', rows, changes={})
    assert no_op.status_code == 200 and no_op.json()['count'] == '0'
    for changes in ({'business_purpose': ' '}, {'miles': '1.0'}, {'vehicle_id': foreign_vehicle['id']},
                    {'tag_ids': [ids['tags'], ids['tags']]}):
        assert batch(client, 'mileage', 'update', rows, changes=changes).status_code == 422
    assert snapshot(database) == before

    edited = batch(client, 'mileage', 'update', rows,
                   changes={'destination': 'Shared destination', 'vehicle_id': None})
    assert edited.status_code == 200, edited.text
    assert edited.json()['count'] == '2'
    fresh = [alpha.mileage.get_trip(row['id']).as_record() for row in rows]
    for original, current in zip(rows, fresh):
        assert current['destination'] == 'Shared destination'
        assert current['vehicle_id'] is None and current['vehicle'] == ''
        for field in ('id', 'trip_date', 'miles', 'start_location', 'business_purpose', 'tag_ids', 'notes'):
            assert current[field] == original[field]
    assert snapshot(database)['entries'] == before['entries']
    before_stale = snapshot(database)
    assert batch(client, 'mileage', 'delete', [fresh[0], rows[1]]).status_code == 409
    assert snapshot(database) == before_stale
    assert batch(client, 'mileage', 'update', fresh, changes={'tag_ids': []}).json()['count'] == '1'
    fresh = [alpha.mileage.get_trip(row['id']).as_record() for row in rows]
    assert all(not row['tag_ids'] for row in fresh)
    assert batch(client, 'mileage', 'delete', fresh).json()['count'] == '2'
    assert {trip.id for trip in alpha.mileage.list_trips()} == {ids['mileage']}
    assert not beta.mileage.list_trips()


def test_mixed_use_bulk_assigns_payee_to_selected_sources_and_existing_projections(database, commercial):
    alpha, _, (client, _), ids = commercial
    first = alpha.mixed_use.create(**mixed(source_id='one', payee_id=ids['payees']))
    second = alpha.mixed_use.create(**mixed(source_id='two', payee_id=''))
    unselected = alpha.mixed_use.create(**mixed(source_id='untouched', payee_id=ids['payees']))
    payee = alpha.payees.create('Replacement vendor')

    edited = batch(client, 'mixed-use', 'update', [first, second], changes={'payee_id': payee['id']})

    assert edited.status_code == 200, edited.text
    assert edited.json()['count'] == '2'
    projections = {row['id']: row for row in alpha.transactions.list() if row['source_type'] == 'mixed_use_expense'}
    assert set(projections) == {row['linked_transaction_id'] for row in (first, second, unselected)}
    for original in (first, second, unselected):
        current = alpha.mixed_use.get(original['id'])
        expected_payee = original['payee_id'] if original is unselected else payee['id']
        assert current['linked_transaction_id'] == original['linked_transaction_id']
        assert current['payee_id'] == projections[original['linked_transaction_id']]['payee_id'] == expected_payee


def test_mixed_use_updates_existing_projections_and_retains_receipt_links(database, commercial):
    alpha, _, (client, _), ids = commercial
    with database.transaction() as connection:
        receipt = document(connection, 'alpha')
    first = alpha.mixed_use.create(**mixed(source_id='one', payee_id=ids['payees'], receipt_references=[receipt]))
    second = alpha.mixed_use.create(**mixed(source_id='two', tag_ids=[ids['tags']], total_expense='240.00'))
    rows = [first, second]
    before = snapshot(database)
    assert batch(client, 'mixed-use', 'update', rows, changes={}).json()['count'] == '0'
    assert batch(client, 'mixed-use', 'update', rows, changes={'total_expense': '1.00'}).status_code == 422
    assert snapshot(database) == before
    alternate = alpha.categories.create('Travel', kind='Expense')
    changed = batch(client, 'mixed-use', 'update', rows, changes={
        'category_id': alternate['id'], 'payee_id': '', 'tag_ids': [ids['tags']],
    })
    assert changed.status_code == 200, changed.text
    assert changed.json()['count'] == '2'
    fresh = [alpha.mixed_use.get(row['id']) for row in rows]
    entries = {row['id']: row for row in alpha.transactions.list()}
    for original, current in zip(rows, fresh):
        linked = current['linked_transaction_id']
        assert linked == original['linked_transaction_id']
        assert entries[linked]['amount'] == original['allocated_amount']
        for ref, target in {'category_id': alternate['id'], 'payee_id': '', 'tag_ids': [ids['tags']]}.items():
            assert current[ref] == entries[linked][ref] == target
        for field in ('txn_date', 'account_id', 'total_expense', 'business_use_percentage', 'allocated_amount',
                      'allocation_rationale', 'description', 'reference', 'receipt_references'):
            assert current[field] == original[field]
        assert entries[linked]['receipt_references'] == current['receipt_references']

    original_delete = PostgresMixedUseRepository.delete_pair

    def fail_second(repository, connection, source_id, entry_id):
        if source_id == 'two':
            raise StorageError('Synthetic second pair failure')
        original_delete(repository, connection, source_id, entry_id)

    before = snapshot(database)
    assert batch(client, 'mixed-use', 'delete', rows).status_code == 409
    with patch.object(PostgresMixedUseRepository, 'delete_pair', fail_second):
        assert batch(client, 'mixed-use', 'delete', fresh).status_code == 503
    assert snapshot(database) == before
    assert batch(client, 'mixed-use', 'delete', fresh).json()['count'] == '2'
    assert not alpha.mixed_use.sources()
    assert {row['id'] for row in alpha.transactions.list()} == {'expense'}
    with database.transaction(read_only=True) as connection:
        assert connection.scalar(text('SELECT storage_key FROM documents')) == receipt['id']
        assert connection.scalar(text('SELECT count(*) FROM document_links')) == 0


@pytest.mark.parametrize('resource', ['mileage', 'mixed-use'])
def test_batch_rejects_other_business_baselines_even_with_same_ids(database, commercial, resource):
    alpha, beta, (client, _), _ = commercial
    if resource == 'mixed-use':
        row = alpha.mixed_use.create(**mixed(source_id='shared'))
        beta.mixed_use.create(**mixed(source_id='shared'))
    else:
        row = alpha.mileage.create_trip(**TRIP).as_record()
        # Distinct trips in both scopes. A foreign ID must not resolve from the
        # selected business even though a loaded baseline accompanies it.
        beta.mileage.create_trip(**TRIP)
    runtime = client.app.state.runtime
    with patch.object(runtime, 'resolve_context', return_value=replace(runtime.resolve_context(None), entity_id='beta')):
        before = snapshot(database)
        result = batch(client, resource, 'delete', [row], prefix=PREFIX.replace('alpha', 'beta'))
    assert result.status_code == (409 if resource == 'mixed-use' else 404), result.text
    assert snapshot(database) == before
