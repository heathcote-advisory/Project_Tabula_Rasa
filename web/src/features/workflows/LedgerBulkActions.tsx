import { useState } from 'react';
import { api, type Schemas } from '../../api/client';
import { useEntity } from '../../app/context';
import { BulkConfirmation } from './BulkConfirmation';
import { BulkExpenseReferences, BulkTagsField } from './BulkFields';
import { ActionButton, SectionHeader } from '../../components/VisualPrimitives';
import { ErrorNotice, SuccessNotice } from '../../components/States';
import { useProtectedMutation } from '../concurrency/mutations';
import { useReferenceChoices } from '../concurrency/useReferenceChoices';

function amountTotal(rows: Schemas['LedgerItem'][]) {
  const cents = rows.reduce((sum, row) => sum + BigInt(row.amount.replace('.', '').replace('-', '')), 0n);
  return `${cents / 100n}.${(cents % 100n).toString().padStart(2, '0')}`;
}

export function LedgerBulkActions({ selected, loaded, onCopy, onJournalCopy, onApplied, onAction }: {
  selected: Schemas['LedgerItem'][];
  loaded: { transactions: Schemas['Transaction'][]; journals: Schemas['Journal'][] };
  onCopy: (draft: Schemas['TransactionChanges'], sourceId: string) => void;
  onJournalCopy: (draft: Schemas['JournalChanges']) => void;
  onApplied: (message: string) => void; onAction?: () => void;
}) {
  const session = useEntity();
  const choices = useReferenceChoices(session);
  const transactions = selected.filter(row => row.entry_type === 'transaction')
    .flatMap(row => loaded.transactions.filter(record => record.id === row.record_id));
  const journals = selected.filter(row => row.entry_type === 'journal')
    .flatMap(row => loaded.journals.filter(record => record.id === row.record_id));
  const records = [...transactions, ...journals];
  const hasJournals = journals.length > 0;
  const protectedSelection = selected.some(row => Boolean(row.source_type)) || records.length !== selected.length;
  const selection = { transaction_ids: transactions.map(row => row.id),
    ...(hasJournals && { journal_ids: journals.map(row => row.id) }),
    expected: records.map(row => ({ id: row.id, baseline: row.baseline })) };
  const categoryKind = transactions.length && transactions.every(row => row.kind === transactions[0].kind) && transactions[0].kind !== 'Transfer' ? transactions[0].kind : undefined;
  const [changes, setChanges] = useState<Schemas['TransactionBulkChanges']>({});
  const [failure, setFailure] = useState<unknown>();
  const [result, setResult] = useState<string>();
  const [confirmation, setConfirmation] = useState<'update' | 'delete'>();
  function setField<K extends keyof Schemas['TransactionBulkChanges']>(field: K, value: Schemas['TransactionBulkChanges'][K]) {
    setChanges(current => {
      const next = { ...current };
      if (value === undefined) delete next[field];
      else next[field] = value;
      return next;
    });
  }
  const mutation = useProtectedMutation(session, async (action: 'copy' | 'update' | 'delete') => {
    if (action === 'copy') {
      if (hasJournals) {
        const [source] = journals;
        onJournalCopy(await api.prepareJournalCopy(session, source.id, source.baseline));
      } else {
        const [source] = transactions;
        onCopy(await api.prepareTransactionCopy(session, source.id, source.baseline), source.id);
      }
      return;
    }
    const response = action === 'update' ? await api.bulkUpdateTransactions(session, { ...selection, changes })
      : await api.bulkDeleteTransactions(session, selection);
    const message = `${response.count ?? selected.length} ${hasJournals ? 'entries' : 'transaction(s)'} ${action === 'update' ? 'updated' : 'permanently deleted'}.`;
    setResult(message);
    setChanges({}); setConfirmation(undefined); onApplied(message);
  });
  async function apply(action: 'copy' | 'update' | 'delete') {
    onAction?.();
    setFailure(undefined); setResult(undefined);
    try { await mutation.mutateAsync(action); } catch (error) { setFailure(error); setConfirmation(undefined); }
  }
  return <section className="surface editor" aria-label="Selected transaction actions"><SectionHeader title="Selected transaction actions" />
    <p role="status">{selected.length} selected logical record(s)</p>
    {protectedSelection && <p>Some selected entries are unavailable for changes. Mixed-use and depreciation entries are managed through their source workflows.</p>}
    {result && <SuccessNotice>{result}</SuccessNotice>}{failure !== undefined && <ErrorNotice error={failure} guidance={<p>Leave Bulk mode and select records again to review fresh values before another attempt.</p>} />}
    <fieldset disabled={failure !== undefined || mutation.isPending || protectedSelection || selected.length === 0 || choices.pending || Boolean(choices.error)}>
      <ActionButton disabled={selected.length !== 1} onClick={() => void apply('copy')}>{hasJournals ? 'Copy journal' : 'Copy transaction'}</ActionButton>
      <h3>Apply changes</h3><p>Only checked fields change. Tags replace the complete set.</p>
      {hasJournals ? <p>Selections containing journals support tag changes.</p>
        : <BulkExpenseReferences rows={transactions} categories={choices.categories} payees={choices.payees}
          categoryKind={categoryKind || undefined} changes={changes} set={setField} />}
      <BulkTagsField rows={records} options={choices.tags} value={changes.tag_ids ?? undefined} set={value => setField('tag_ids', value)} />
      <div className="actions"><ActionButton tone="primary" disabled={!Object.keys(changes).length || ('category_id' in changes && !changes.category_id)} onClick={() => setConfirmation('update')}>Review selected changes</ActionButton>
        <ActionButton tone="destructive" onClick={() => setConfirmation('delete')}>Permanently delete selected</ActionButton></div>
    </fieldset>
    {confirmation && <BulkConfirmation action={confirmation} records={hasJournals ? 'ledger entries' : 'transactions'} count={selected.length} pending={mutation.isPending}
      onKeep={() => setConfirmation(undefined)} onConfirm={() => void apply(confirmation)}
      changedFields={Object.keys(changes).map(field => ({ category_id: 'Category', payee_id: 'Payee', tag_ids: 'Tags' })[field as keyof Schemas['TransactionBulkChanges']]!)}
      deleteReview={<>{selected.length} {hasJournals ? 'ledger entries' : 'transactions'} with aggregate absolute amount {amountTotal(selected)} will be permanently deleted. Linked receipt files remain available as unreferenced documents.</>} />}
  </section>;
}
