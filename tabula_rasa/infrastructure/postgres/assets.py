"""Fixed assets and immutable depreciation history on canonical postings."""

import json
from decimal import Decimal

from sqlalchemy import text

from tabula_rasa.asset import prepare_asset, _decode_overrides
from tabula_rasa.depreciation_posting import (
    asset_schedule, depreciation_entry_id, validate_depreciation_accounts, validate_depreciation_history,
)
from tabula_rasa.errors import StorageValidationError
from tabula_rasa.reference_data import normalize_tag_ids
from .accounting import PostgresTransactionRepository
from .repository import EntityRepository, insert, new_object, record, replace, serialized
from .source_accounting import tag_fields, write_tags


ASSET_FIELDS = ('id', 'name', 'asset_type', 'notes', 'cost_basis', 'salvage_value', 'depreciation_method',
                'accumulated_depreciation_account_id', 'payee_id', 'reference', 'status', 'created_at', 'updated_at')
ANNUAL_FIELDS = ('useful_life_years', 'depreciation_convention', 'rounding_unit', 'short_tax_years')
ASSET_MAPPING = {'depreciation_expense_account_id': 'expense_category_id',
                 'source_transaction_id': 'source_entry_id'}


class PostgresAssetRepository(EntityRepository):
    def __init__(self, database, entity_id):
        super().__init__(database, entity_id)
        self.transactions = PostgresTransactionRepository(database, entity_id)

    def project(self, connection, row):
        result = record(row, 'fixed_assets', ASSET_FIELDS)
        for field in ('acquisition_date', 'depreciation_start_date', 'retired_date'):
            result[field] = row[field].isoformat() if row[field] else ''
        result['useful_life_quarters'] = str(row['useful_life_quarters'] or '')
        if row['useful_life_years'] is not None:
            result.update({field: serialized(row[field]) for field in ANNUAL_FIELDS})
            result['useful_life_years'] = format(row['useful_life_years'].normalize(), 'f')
        for field, column in ASSET_MAPPING.items():
            result[field] = row[column] or ''
        overrides = connection.execute(text(
            'SELECT * FROM asset_period_overrides WHERE entity_id=:scope AND asset_id=:id ORDER BY sequence'
        ), {'scope': self.entity_id, 'id': row['id']}).mappings()
        result['schedule_overrides'] = json.dumps({str(item['sequence']): {
            'amount': serialized(item['amount']), 'reason': item['reason'],
            **({'editor': item['editor'], 'timestamp': serialized(item['edited_at'])} if item['editor'] else {}),
        } for item in overrides}, separators=(',', ':'))
        result.update(tag_fields(connection, self.entity_id, 'asset_tags', 'asset_id', row['id']))
        result['payee'] = connection.scalar(text('SELECT name FROM payees WHERE entity_id=:scope AND id=:id'),
                                            {'scope': self.entity_id, 'id': row['payee_id']}) or ''
        return result

    def list(self, *, fresh=False):
        with self.operation(read_only=True) as connection:
            result = [self.project(connection, row) for row in self.rows(connection, 'fixed_assets')]
            return sorted(result, key=lambda item: (item['status'] != 'active', item['name'].casefold()))

    def history(self, connection, asset_id):
        rows = connection.execute(text(
            'SELECT e.*, d.sequence, d.applies_to_sequence, d.amount AS event_amount '
            'FROM depreciation_events d JOIN entries e ON e.entity_id=d.entity_id AND e.id=d.entry_id '
            'WHERE d.entity_id=:scope AND d.asset_id=:id ORDER BY coalesce(d.applies_to_sequence,d.sequence), '
            'd.sequence < 0, d.sequence DESC'
        ), {'scope': self.entity_id, 'id': asset_id}).mappings()
        return [self.project_event(connection, row) for row in rows]

    def project_event(self, connection, row):
        if row['applies_to_sequence'] is None:
            result = self.transactions.project(connection, row)
        else:
            result = dict(id=row['id'], txn_date=row['txn_date'].isoformat(),
                          amount=serialized(row['event_amount']), source_type='depreciation',
                          source_id=row['depreciation_asset_id'])
        return dict(result, depreciation_sequence=row['applies_to_sequence'] or row['sequence'],
                    depreciation_revision=row['sequence'] < 0)

    def read(self, asset_id, *, fresh=False):
        with self.operation(read_only=True) as connection:
            row = self.get_row(connection, 'fixed_assets', asset_id)
            return self.project(connection, row), self.history(connection, asset_id)

    def validate_references(self, connection, data, references):
        validate_depreciation_accounts(data, references.accounts, references.categories)
        if data['payee_id'] and data['payee_id'] not in references.payees:
            raise StorageValidationError('The asset payee does not exist in this entity.')
        if any(tag not in references.tags for tag in normalize_tag_ids(data['tag_ids'])):
            raise StorageValidationError('An asset tag does not exist in this entity.')
        if data['source_transaction_id']:
            # The FK protects deletion; projection kind cannot change through
            # the canonical accounting repositories.
            self.transactions.entry(connection, data['source_transaction_id'])

    def write(self, connection, prepared, *, create=False, current_asset=None):
        values = {field: prepared[field] for field in ASSET_FIELDS if field not in {'id', 'created_at', 'updated_at'}}
        values.update({field: prepared.get(field) for field in ANNUAL_FIELDS})
        for field in ('acquisition_date', 'depreciation_start_date', 'retired_date', 'useful_life_quarters'):
            values[field] = prepared[field] or None
        for field, column in ASSET_MAPPING.items():
            values[column] = prepared[field] or None
        for field in ('payee_id', 'accumulated_depreciation_account_id'):
            values[field] = values[field] or None
        if create:
            insert(connection, 'fixed_assets', new_object(self.entity_id, id=prepared['id'],
                   created_at=prepared['created_at'], **values))
        elif any(prepared.get(field) != current_asset.get(field) for field in prepared
                 if field not in {'created_at', 'updated_at', 'schedule_overrides', 'tag_ids'}):
            replace(connection, 'fixed_assets', self.entity_id, prepared['id'], values)
        if create or normalize_tag_ids(prepared['tag_ids']) != normalize_tag_ids(current_asset['tag_ids']):
            write_tags(connection, self.entity_id, 'asset_tags', 'asset_id', prepared['id'], prepared['tag_ids'])
        overrides = _decode_overrides(prepared['schedule_overrides'])
        current = {row['sequence']: row for row in connection.execute(text(
            'SELECT * FROM asset_period_overrides WHERE entity_id=:scope AND asset_id=:id'
        ), {'scope': self.entity_id, 'id': prepared['id']}).mappings()}
        for sequence in sorted(set(current) - set(overrides)):
            connection.execute(text('DELETE FROM asset_period_overrides WHERE entity_id=:scope AND asset_id=:id AND sequence=:seq'),
                               {'scope': self.entity_id, 'id': prepared['id'], 'seq': sequence})
        for sequence, details in sorted(overrides.items()):
            values = dict(amount=details['amount'], reason=details['reason'],
                          editor=details.get('editor'), edited_at=details.get('timestamp'))
            if sequence not in current:
                insert(connection, 'asset_period_overrides', dict(values, entity_id=self.entity_id,
                       asset_id=prepared['id'], sequence=sequence))
            elif any(serialized(current[sequence][field]) != (value or '') for field, value in values.items()):
                connection.execute(text(
                    'UPDATE asset_period_overrides SET amount=:amount,reason=:reason,editor=:editor,'
                    'edited_at=:edited_at,updated_at=clock_timestamp() '
                    'WHERE entity_id=:scope AND asset_id=:id AND sequence=:seq'
                ), dict(values, scope=self.entity_id, id=prepared['id'], seq=sequence))
        return self.project(connection, self.get_row(connection, 'fixed_assets', prepared['id']))

    def create(self, record):
        prepared = prepare_asset(record, asset_id=record['id'], created_at=record['created_at'])
        with self.operation() as connection:
            refs = self.transactions.references(connection, lock=True)
            self.validate_references(connection, prepared, refs)
            return self.write(connection, prepared, create=True)

    def update(self, asset_id, *, expected=None, build):
        with self.operation() as connection:
            refs = self.transactions.references(connection, lock=True, root_keys=[self.key('fixed_assets', asset_id)])
            row = self.get_row(connection, 'fixed_assets', asset_id)
            current = self.project(connection, row)
            self.check_expected(row, 'fixed_assets', expected, current)
            prepared = dict(build(current, self.history(connection, asset_id)))
            if prepared.get('id') != asset_id:
                raise StorageValidationError('Asset identity cannot change.')
            prepared = prepare_asset(prepared, asset_id=asset_id, created_at=current['created_at'])
            self.validate_references(connection, prepared, refs)
            return self.write(connection, prepared, current_asset=current)

    def delete(self, asset_id, *, expected=None, validate):
        with self.operation() as connection:
            row = self.get_row(connection, 'fixed_assets', asset_id, lock=True)
            current = self.project(connection, row)
            self.check_expected(row, 'fixed_assets', expected, current)
            validate(current, self.history(connection, asset_id))
            self.delete_row(connection, 'fixed_assets', asset_id)

    def post(self, asset_id, *, expected=None, build):
        with self.operation() as connection:
            refs = self.transactions.references(connection, lock=True, root_keys=[self.key('fixed_assets', asset_id)])
            row = self.get_row(connection, 'fixed_assets', asset_id)
            asset = self.project(connection, row)
            self.check_expected(row, 'fixed_assets', expected, asset)
            period_ids = [depreciation_entry_id(asset_id, period.sequence) for period in asset_schedule(asset)]
            history = self.history(connection, asset_id)
            posted_ids = [event['id'] for event in history]
            # Primary event IDs must also be free of collisions with ordinary entries.
            collisions = connection.execute(text(
                "SELECT id FROM entries WHERE entity_id=:scope AND id=ANY(:ids) AND NOT id=ANY(:posted)"
            ), {'scope': self.entity_id, 'ids': period_ids, 'posted': posted_ids}).scalars()
            pending = list(build(asset, refs, [*history, *({'id': key} for key in collisions)]))
            validate_depreciation_accounts(asset, refs.accounts, refs.categories, required=True, active=True)
            if not asset.get('useful_life_years'):
                validate_depreciation_history([asset], [*history, *pending], refs.accounts, refs.categories)
            sequences = {identity: index for index, identity in enumerate(period_ids, 1)}
            result = []
            for prepared in pending:
                if 'event_sequence' in prepared:
                    self.write_adjustment(connection, asset, prepared)
                    sequence = prepared['event_sequence']
                else:
                    self.transactions.write(connection, prepared['id'], prepared, create=True,
                                            owner=('depreciation_asset_id', asset_id))
                    sequence = sequences[prepared['id']]
                insert(connection, 'depreciation_events', dict(
                    entity_id=self.entity_id, asset_id=asset_id, sequence=sequence,
                    entry_id=prepared['id'], scheduled_date=prepared['txn_date'], amount=prepared['amount'],
                    applies_to_sequence=prepared.get('depreciation_sequence'),
                ))
                result.append(prepared if sequence < 0 else
                              self.transactions.project(connection, self.transactions.entry(connection, prepared['id'])))
        return result

    def write_adjustment(self, connection, asset, prepared):
        identity = prepared['id']
        amount = Decimal(prepared['amount'])
        expense_side, offset_side = ('Debit', 'Credit') if amount > 0 else ('Credit', 'Debit')
        insert(connection, 'entries', new_object(
            self.entity_id, id=identity, projection_kind='journal', depreciation_asset_id=asset['id'],
            txn_date=prepared['txn_date'], description=prepared['description'], reference=asset['reference'],
        ))
        from .accounting import PostgresJournalRepository

        PostgresJournalRepository(self.database, self.entity_id).write_lines(connection, identity, [
            dict(id=f'{identity}:1', side=expense_side, amount=abs(amount),
                 target_type='category', target_id=asset['depreciation_expense_account_id']),
            dict(id=f'{identity}:2', side=offset_side, amount=abs(amount),
                 target_type='account', target_id=asset['accumulated_depreciation_account_id']),
        ])
