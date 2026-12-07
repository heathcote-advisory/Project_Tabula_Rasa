import { useState } from 'react';
import { Notice, SuccessNotice } from '../../components/States';
import { useNavigate } from 'react-router-dom';
import { api, type Schemas } from '../../api/client';
import { useEntity } from '../../app/context';
import { TransactionFields, JournalFields } from '../concurrency/BookkeepingEditors';
import { useReferenceChoices } from '../concurrency/useReferenceChoices';
import { CreateEditor } from './CreateEditor';
import { journalTotals } from './journalDraft';
import { localDate } from '../../components/localDate';
import { ActionButton, PageHeader } from '../../components/VisualPrimitives';

export function EntryCreator({ resource }: { resource: 'transactions' | 'journals' }) {
  const session = useEntity();
  const choices = useReferenceChoices(session);
  const navigate = useNavigate();
  const close = () => navigate('/' + resource);
  if (!session.capabilities.includes('bookkeeping:write')) return <Notice severity="error" title="Entry creation unavailable" urgent={false}><p>This business is read-only.</p></Notice>;
  if (resource === 'transactions') return <><PageHeader title="Add transaction" /><CreateEditor<Schemas['TransactionChanges']> title="Save transaction" onClose={close}
    initial={() => ({ txn_date: localDate(), kind: 'Expense', amount: '', account_id: '', to_account_id: '', category_id: '',
      payee_id: '', tag_ids: [], description: '', reference: '', new_payee_name: '', new_tag_name: '' })}
    canSubmit={values => !choices.pending && !choices.error && Boolean(values.account_id) &&
      choices.accounts.some(row => row.id === values.account_id && row.active) &&
      (values.kind === 'Transfer' ? choices.accounts.filter(row => row.active).length >= 2 && Boolean(values.to_account_id)
        : Boolean(values.category_id) && choices.categories.some(row => row.id === values.category_id && row.kind === values.kind))}
    create={(values, transaction_id) => api.createTransaction(session, { ...values, transaction_id, copied_from_transaction_id: '',
      to_account_id: values.kind === 'Transfer' ? values.to_account_id : '', category_id: values.kind === 'Transfer' ? '' : values.category_id })}
    fields={form => <TransactionFields form={form} creating />} /></>;
  return <><PageHeader title="Add journal" /><JournalCreateEditor onClose={close} /></>;
}

export function JournalCreateEditor({ draft, onClose }: { draft?: Schemas['JournalChanges']; onClose: () => void }) {
  const session = useEntity();
  const choices = useReferenceChoices(session);
  const [copied, setCopied] = useState(false);
  if (copied) return <><SuccessNotice>Journal copied.</SuccessNotice>
    <ActionButton onClick={onClose}>Back to records</ActionButton></>;
  return <CreateEditor<Schemas['JournalChanges']> title={draft ? 'Save journal copy' : 'Save journal'} onClose={onClose} prefilledDraft={Boolean(draft)}
    initial={() => draft ?? ({ txn_date: localDate(), description: '', reference: '', tag_ids: [], postings: ['Debit', 'Credit'].map(side => ({
      id: crypto.randomUUID(), target_type: 'account', target_id: '', side, amount: '', payee_id: '', new_payee_name: '', description: '' })) })}
    canSubmit={values => !choices.pending && !choices.error && journalTotals(values.postings).balanced}
    create={async (values, entry_id) => {
      const created = await api.createJournal(session, { ...values, entry_id });
      if (draft) setCopied(true);
      return created;
    }}
    fields={form => <JournalFields form={form} creating={!draft} />} />;
}
