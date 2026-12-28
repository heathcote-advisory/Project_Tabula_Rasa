"""Permanent account removal through the scoped, audited HTTP workflow."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import event, text

from tests.postgres._support import account as insert_account
from tests.postgres.core_support import expense, journal_lines
from tests.postgres.secondary_support import asset, mixed, schedule
from tests.postgres.test_audit import reader
from tests.postgres.test_http_baselines import CHANGES, HEADERS, PREFIX, commercial as commercial, loaded, snapshot


def delete(client, account):
    return client.request('DELETE', PREFIX + 'accounts/' + account['id'], headers=HEADERS,
                          json={'baseline': account['baseline']})


@pytest.mark.parametrize('inactive', [False, True])
def test_delete_unused_account_preserves_audit_and_other_business(database, commercial, inactive):
    _, beta, (client, other), _ = commercial
    beta.transactions.create(transaction_id='other', **expense(account_id='bank'))
    account = loaded(client, 'accounts', 'bank')
    if inactive:
        account = client.post(PREFIX + 'accounts/bank/deactivate', headers=HEADERS,
                              json={'baseline': account['baseline']}).json()
    history = reader(database).query(target_type='accounts', target_id='bank')
    assert history
    response = delete(client, account)
    assert response.status_code == 200 and response.json()['status'] == 'fully_applied'
    for active_only in (True, False):
        rows = other.get(PREFIX + 'accounts', params={'active_only': active_only}).json()['items']
        assert 'bank' not in {row['id'] for row in rows}
    events = reader(database).query(target_type='accounts', target_id='bank')
    assert events[:-1] == history
    assert events[-1]['action'] == 'delete' and events[-1]['source'] == 'delete_account'
    assert 'bank' in {row['id'] for row in beta.accounts.list()}
    assert delete(client, account).status_code == 404


def test_delete_waiting_for_business_lock_sees_new_child(database, commercial):
    _, _, (client, _), _ = commercial
    account = loaded(client, 'accounts', 'bank')
    locking = Event()

    @event.listens_for(database.engine, 'before_cursor_execute')
    def observe_lock(conn, cursor, statement, parameters, context, executemany):
        if 'FROM business_entities' in statement and 'FOR UPDATE' in statement:
            locking.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with database.transaction() as connection:
            connection.execute(text("SELECT id FROM business_entities WHERE id='alpha' FOR UPDATE"))
            insert_account(connection, account_id='late', parent='bank')
            locking.clear()
            pending = pool.submit(delete, client, account)
            assert locking.wait(10)
        response = pending.result(timeout=10)
    assert response.status_code == 409 and response.json()['error']['code'] == 'account_children'
    assert loaded(client, 'accounts', 'late')['parent_id'] == 'bank'
    assert loaded(client, 'accounts', 'bank') == account


@pytest.mark.parametrize('case,code', [
    ('balance', 'account_balance'), ('edit', 'stale'),
    ('child', 'account_children'), ('inactive_child', 'account_children'),
    ('offsetting', 'account_history'), ('journal', 'account_history'),
    ('schedule', 'account_schedule'), ('mixed', 'account_mixed_use'), ('asset', 'account_asset'),
])
def test_recheck_before_delete_preserves_all_records(database, commercial, case, code):
    alpha, _, (client, other), _ = commercial
    if case == 'balance':
        alpha.accounts.update('bank', opening_balance='-0.01')
    account = loaded(client, 'accounts', 'bank')
    if case == 'edit':
        assert other.patch(PREFIX + 'accounts/bank', headers=HEADERS,
                           json={'baseline': account['baseline'], 'changes': CHANGES['accounts']}).status_code == 200
    elif case in ('child', 'inactive_child'):
        child = alpha.accounts.create('Child', 'Bank', parent_id='bank')
        if case == 'inactive_child':
            alpha.accounts.deactivate(child['id'])
    elif case == 'offsetting':
        alpha.transactions.create(transaction_id='out', **expense(account_id='bank'))
        alpha.transactions.create(transaction_id='in', **expense(kind='Income', account_id='bank', category_id='sales'))
    elif case == 'journal':
        lines = journal_lines(prefix='new')
        lines[1]['target_id'] = 'bank'
        alpha.journals.create(entry_id='new', txn_date='2026-10-05', postings=lines)
    elif case == 'schedule':
        alpha.recurring.create_expense(schedule_id='new', **schedule(account_id='bank'))
        alpha.recurring.pause('new')
    elif case == 'mixed':
        alpha.mixed_use.create(source_id='new', linked_transaction_id='linked', **mixed(account_id='bank'))
    elif case == 'asset':
        alpha.assets.create(asset_id='new', **asset('bank'))
    before = snapshot(database)
    response = delete(client, account)
    assert response.status_code == 409 and response.json()['error']['code'] == code
    assert snapshot(database) == before
