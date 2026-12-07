"""Journal metadata and mixed ledger actions through protected entity routes."""

from dataclasses import replace

from tabula_rasa.bookkeeping_export.accounting import ledger_snapshot
from tabula_rasa.bookkeeping_export.format import validate_artifact
from tabula_rasa.infrastructure.postgres.composition import create_postgres_export_service
from tests.postgres.core_support import expense, journal_lines
from tests.postgres.test_http_baselines import HEADERS, PREFIX, loaded, snapshot
from tests.postgres.test_http_mileage_documents import (
    commercial as commercial, document_clients as document_clients,
    document_store as document_store, upload,
)
from tests.postgres.test_periods import close
from tests.test_financial_csv import csv_rows


def selection(client, *, journal='journal'):
    transaction = loaded(client, 'transactions', 'expense')
    entry = loaded(client, 'journals', journal)
    return {
        'transaction_ids': [transaction['id']], 'journal_ids': [entry['id']],
        'expected': [{key: row[key] for key in ('id', 'baseline')} for row in (transaction, entry)],
    }


def test_journal_metadata_copy_and_atomic_inline_payee(database, commercial):
    alpha, beta, (client, _), ids = commercial
    foreign_tag = beta.tags.create('Other business')['id']
    lines = [{**line, 'id': 'adjustment:' + line['id']} for line in journal_lines()]
    lines[0]['new_payee_name'] = 'New vendor'
    body = {
        'entry_id': 'adjustment', 'txn_date': '2026-11-01', 'description': 'Accrual',
        'reference': '=external-reference', 'tag_ids': [ids['tags']], 'postings': lines,
    }
    before = snapshot(database)
    for changed in ({'tag_ids': [foreign_tag]}, {'postings': [lines[0], {**lines[1], 'target_id': 'absent'}]}):
        denied = client.post(PREFIX + 'journals', headers=HEADERS, json={**body, **changed})
        assert denied.status_code == 422 and snapshot(database) == before
    created = client.post(PREFIX + 'journals', headers=HEADERS, json=body)
    assert created.status_code == 201, created.text
    source = created.json()
    payee = next(row for row in alpha.payees.list() if row['name'] == 'New vendor')
    assert source['postings'][0]['payee_id'] == payee['id'] and not beta.payees.list()
    tag_query = client.get(PREFIX + 'ledger', params={'kind': 'Journal', 'tag_ids': ids['tags']}).json()['items']
    assert len(tag_query) == 1
    parent = tag_query[0]
    assert parent['id'] == 'journal:adjustment' and parent['tags'] == ['Job']
    assert parent['reference'] == '=external-reference' and len(parent['postings']) == len(lines)
    for path, params in (('exports/journal-postings.csv', None),
                         ('ledger/selected.csv', {'entry_ids': 'journal:adjustment'})):
        rows = csv_rows(client.get(PREFIX + path, params=params).content)[1]
        with_reference = [row for row in rows if row['Reference']]
        assert len(with_reference) == (2 if params is None else 1)
        assert all(row['Reference'] == "'=external-reference" and row['Tags'] == 'Job' for row in with_reference)

    path = PREFIX + 'journals/adjustment'
    before = snapshot(database)
    draft_response = client.post(path + '/copy-draft', headers=HEADERS, json={'baseline': source['baseline']})
    assert draft_response.status_code == 200 and snapshot(database) == before
    draft = draft_response.json()
    assert {line['id'] for line in draft['postings']}.isdisjoint(line['id'] for line in source['postings'])
    assert [{k: v for k, v in line.items() if k != 'id'} for line in source['postings']] == [
        {k: v for k, v in line.items() if k != 'id'} for line in draft['postings']
    ]
    assert all(draft[key] == source[key] for key in ('txn_date', 'description', 'tag_ids', 'reference'))
    copy = client.post(PREFIX + 'journals', headers=HEADERS, json={**draft, 'entry_id': 'copy'})
    assert copy.status_code == 201, copy.text
    new_lines = [{**line, 'payee_id': '', 'new_payee_name': 'Inline edit vendor'} for line in source['postings']]
    edit = client.patch(path, headers=HEADERS, json={
        'baseline': source['baseline'], 'changes': {'txn_date': source['txn_date'], 'description': source['description'],
                                                   'reference': '', 'tag_ids': [], 'postings': new_lines},
    })
    assert edit.status_code == 200, edit.text
    updated = edit.json()
    assert updated['reference'] == '' and updated['tag_ids'] == []
    assert len({line['payee_id'] for line in updated['postings']}) == 1
    assert next(row for row in alpha.payees.list() if row['id'] == updated['postings'][0]['payee_id'])['name'] == 'Inline edit vendor'
    assert client.post(path + '/copy-draft', headers=HEADERS, json={'baseline': source['baseline']}).status_code == 409


def test_mixed_tag_and_delete_reject_stale_foreign_and_closed_entries(database, commercial):
    alpha, beta, (client, _), ids = commercial
    beta.transactions.create(transaction_id='expense', **expense())
    beta.journals.create(entry_id='journal', txn_date='2026-10-05', postings=journal_lines())
    tag = alpha.tags.create('Reconciled')['id']
    selected = selection(client)
    path = PREFIX + 'transactions/bulk/'
    before = snapshot(database)
    for invalid in ({**selected, 'changes': {'payee_id': ''}},
                    {**selected, 'journal_ids': ['journal', 'journal'], 'changes': {'tag_ids': [tag]}}):
        assert client.post(path + 'update', headers=HEADERS, json=invalid).status_code == 422
        assert snapshot(database) == before
    response = client.post(path + 'update', headers=HEADERS, json={**selected, 'changes': {'tag_ids': [tag]}})
    assert response.status_code == 200 and response.json()['count'] == '2'
    assert alpha.journals.get('journal')['tag_ids'] == alpha.transactions.list()[0]['tag_ids'] == [tag]
    assert beta.journals.get('journal')['tag_ids'] == beta.transactions.list()[0]['tag_ids'] == []
    before = snapshot(database)
    assert client.post(path + 'delete', headers=HEADERS, json=selected).status_code == 409
    assert snapshot(database) == before
    current = selection(client)
    cleared = client.post(path + 'update', headers=HEADERS, json={
        'transaction_ids': [], 'journal_ids': ['journal'],
        'expected': [current['expected'][1]], 'changes': {'tag_ids': []},
    })
    assert cleared.status_code == 200 and cleared.json()['count'] == '1'
    assert alpha.journals.get('journal')['tag_ids'] == []
    assert alpha.transactions.list()[0]['tag_ids'] == [tag]
    current = selection(client)
    before = snapshot(database)
    runtime = client.app.state.runtime
    original = runtime.resolve_context
    runtime.resolve_context = lambda request: replace(original(request), entity_id='beta')
    try:
        denied = client.post(path.replace('/alpha/', '/beta/') + 'delete', headers=HEADERS, json=current)
        assert denied.status_code == 409 and denied.json()['error']['code'] == 'stale'
    finally:
        runtime.resolve_context = original
    assert snapshot(database) == before
    close(database, alpha)
    open_entry = alpha.transactions.create(transaction_id='open', **expense(txn_date='2026-11-01'))
    closed_selection = {
        **current, 'transaction_ids': ['open'],
        'expected': [current['expected'][1], {'id': 'open', 'baseline': open_entry['baseline']}],
    }
    before = snapshot(database)
    for action, extra in [('delete', {}), ('update', {'changes': {'tag_ids': [ids['tags']]}})]:
        refused = client.post(path + action, headers=HEADERS, json={**closed_selection, **extra})
        assert refused.status_code == 409 and refused.json()['error']['code'] == 'period_closed'
        assert snapshot(database) == before


def test_journal_receipts_belong_to_parent_and_survive_confirmed_bulk_delete(database, commercial, document_clients, document_store):
    alpha, beta, _, ids = commercial
    client, other = document_clients
    journal = loaded(client, 'journals', 'journal')
    doc = upload(client).json()
    path = PREFIX + 'journals/journal/receipts'
    assert client.get(path).json()['items'] == []
    assert client.post(PREFIX + 'transactions/journal/receipts', headers=HEADERS, json={'document_id': doc['id']}).status_code == 422
    assert client.post(path.replace('/journal/', '/expense/'), headers=HEADERS, json={'document_id': doc['id']}).status_code == 422
    assert client.post(path.replace('/alpha/', '/beta/'), headers=HEADERS, json={'document_id': doc['id']}).status_code == 403
    assert client.post(path, headers=HEADERS, json={'document_id': doc['id']}).status_code == 200
    fresh = alpha.journals.get('journal')
    alpha.journals.update('journal', expected=fresh, reference='Supporting invoice', tag_ids=[ids['tags']])
    artifact = create_postgres_export_service(database, 'alpha').export()
    assert validate_artifact(artifact, entity_id='alpha') == artifact
    assert ledger_snapshot(artifact['domains']) == alpha.reporting.read_ledger()
    assert client.get(path).json()['items'] == [doc]
    assert client.get(PREFIX + 'documents').json()['items'] == []
    assert client.get(PREFIX + 'ledger', params={'kind': 'Journal'}).json()['items'][0]['receipt_count'] == 1
    outdated = other.request('DELETE', PREFIX + 'journals/journal', headers=HEADERS, json={'baseline': journal['baseline']})
    assert outdated.status_code == 409 and outdated.json()['error']['code'] == 'stale'
    assert client.delete(path + '/' + doc['id'], headers=HEADERS).status_code == 200
    assert client.get(PREFIX + 'documents').json()['items'] == [doc]
    assert client.post(path, headers=HEADERS, json={'document_id': doc['id']}).status_code == 200
    result = client.post(PREFIX + 'transactions/bulk/delete', headers=HEADERS, json=selection(client))
    assert result.status_code == 200 and result.json()['count'] == '2'
    assert client.get(PREFIX + 'ledger').json()['items'] == []
    assert client.get(PREFIX + 'documents').json()['items'] == [doc]
    assert client.get(PREFIX + 'documents/' + doc['id'] + '/content').status_code == 200
    assert document_store.delete_calls == 0 and beta.journals.list() == []
