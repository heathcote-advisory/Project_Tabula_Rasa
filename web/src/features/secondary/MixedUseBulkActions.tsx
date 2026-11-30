import { api, type Schemas } from '../../api/client';
import { useEntity } from '../../app/context';
import { downloadCsv } from '../../components/downloadCsv';
import { useReferenceChoices } from '../concurrency/useReferenceChoices';
import { BulkExpenseReferences, BulkTagsField } from '../workflows/BulkFields';
import { RecordBulkActions } from '../workflows/RecordBulkActions';
import type { RecordBulkState } from '../workflows/useRecordBulk';

type Source = Schemas['MixedUse'];
type Changes = Schemas['TransactionBulkChanges'];
const labels = { category_id: 'Category', payee_id: 'Payee', tag_ids: 'Tags' };

export function MixedUseBulkActions({ bulk }: { bulk: RecordBulkState<Source> }) {
  const session = useEntity();
  const choices = useReferenceChoices(session);

  function download(rows: Source[]) {
    const names = (items: { id: string; name: string }[]) => new Map(items.map(({ id, name }) => [id, name]));
    const accounts = names(choices.accounts), categories = names(choices.categories), payees = names(choices.payees), tags = names(choices.tags);
    downloadCsv([
      ['Source ID', 'Linked transaction ID', 'Date', 'Account', 'Category', 'Payee', 'Total expense', 'Business use %',
        'Allocated amount', 'Allocation rationale', 'Description', 'Reference', 'Tags', 'Relationship', 'Schedule ID'],
      ...rows.map(row => [row.id, row.linked_transaction_id, row.txn_date, accounts.get(row.account_id) ?? row.account_id,
        categories.get(row.category_id) ?? row.category_id, payees.get(row.payee_id) ?? row.payee_id,
        row.total_expense, row.business_use_percentage, row.allocated_amount, row.allocation_rationale, row.description,
        row.reference, (row.tag_ids ?? []).map(id => tags.get(id) ?? id).join('; '), row.ledger_status, row.recurring_schedule_id]),
    ], 'tabula-rasa-mixed-use-selected.csv');
  }

  return <RecordBulkActions<Source, Changes> bulk={bulk} records="mixed-use expenses" labels={labels}
    loading={choices.pending} error={choices.error}
    blocked={bulk.selected.some(row => row.ledger_status !== 'linked') ? 'Only linked sources can be edited or deleted. You can export the selection.' : undefined}
    valid={changes => changes.category_id !== ''}
    fields={(changes, set) => <>
      <BulkExpenseReferences rows={bulk.selected} categories={choices.categories} payees={choices.payees}
        categoryKind="Expense" changes={changes} set={set} payeeLabel="Payee" />
      <BulkTagsField rows={bulk.selected} options={choices.tags} value={changes.tag_ids ?? undefined} set={value => set('tag_ids', value)} />
    </>}
    update={(selection, changes) => api.bulkUpdateMixedUse(session, { ...selection, changes })}
    remove={selection => api.bulkDeleteMixedUse(session, selection)} download={download}
    reviewDelete={rows => {
      const cents = rows.reduce((sum, row) => sum + BigInt(row.allocated_amount.replace('.', '')), 0n);
      const total = `${cents / 100n}.${(cents % 100n).toString().padStart(2, '0')}`;
      return <>{rows.length} mixed-use expenses with allocated business amount {total} and their linked transactions will be permanently deleted. Linked receipt files remain available as unreferenced documents.</>;
    }} />;
}
