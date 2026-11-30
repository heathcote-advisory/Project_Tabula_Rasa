import { useRef, useState, type ReactNode } from 'react';
import { type Schemas } from '../../api/client';
import { useEntity } from '../../app/context';
import { ErrorNotice, SuccessNotice } from '../../components/States';
import { ActionButton, SectionHeader } from '../../components/VisualPrimitives';
import { useProtectedMutation } from '../concurrency/mutations';
import { BulkConfirmation } from './BulkConfirmation';
import { type RecordBulkState } from './useRecordBulk';

type Loaded = { id: string; baseline: string };
type Selection = Schemas['RecordBulkSelection'];
type Result = Schemas['MutationResult'];

export function RecordBulkMode<R extends { id: string }>({ bulk }: { bulk: RecordBulkState<R> }) {
  return <>
    {bulk.failure !== undefined && <ErrorNotice error={bulk.failure} operation="read" />}
    {bulk.result && <SuccessNotice>{bulk.result}</SuccessNotice>}
    <ActionButton pending={bulk.loading} onClick={() => void bulk.toggleMode()}>
      {bulk.active ? 'Leave Bulk mode' : 'Bulk actions'}
    </ActionButton>
  </>;
}

export function RecordBulkActions<R extends Loaded, C extends object>({ bulk, records, labels, reviewDelete, fields, valid,
  update, remove, download, blocked, loading, error, hint }: {
  bulk: RecordBulkState<R>; records: string; labels: Record<keyof C, string>;
  reviewDelete: (rows: R[]) => ReactNode;
  fields: (changes: C, set: <K extends keyof C>(key: K, value: C[K] | undefined) => void) => ReactNode;
  valid: (changes: C) => boolean;
  update: (selection: Selection, changes: C) => Promise<Result>;
  remove: (selection: Selection) => Promise<Result>; download: (rows: R[]) => void;
  blocked?: string; loading?: boolean; error?: unknown; hint?: string;
}) {
  const session = useEntity();
  const [changes, setChanges] = useState({} as C);
  const [action, setAction] = useState<'update' | 'delete'>();
  const [failure, setFailure] = useState<unknown>();
  const submitting = useRef(false);
  const { selected } = bulk;
  const mutation = useProtectedMutation(session, async (command: 'update' | 'delete') => {
    const selection = { record_ids: selected.map(row => row.id), expected: selected.map(({ id, baseline }) => ({ id, baseline })) };
    return command === 'update' ? update(selection, changes) : remove(selection);
  });
  function setField<K extends keyof C>(key: K, value: C[K] | undefined) {
    setChanges(current => {
      const next = { ...current };
      if (value === undefined) delete next[key];
      else next[key] = value;
      return next;
    });
  }
  async function apply() {
    if (!action || submitting.current) return;
    submitting.current = true;
    bulk.submit();
    try {
      const response = await mutation.mutateAsync(action);
      bulk.applied(`${response.count ?? selected.length} ${records} ${action === 'update' ? 'updated' : 'permanently deleted'}.`);
    } catch (error) {
      setFailure(error);
      setAction(undefined);
    } finally {
      submitting.current = false;
    }
  }
  const title = `Selected ${records} actions`;
  const changed = Object.keys(changes) as (keyof C)[];
  return <section className="surface editor" aria-label={title}><SectionHeader title={title} />
    <p role="status">{selected.length} selected</p>
    {blocked && <p>{blocked}</p>}
    {error !== undefined && <ErrorNotice operation="read" error={error} />}
    {failure !== undefined && <ErrorNotice error={failure} guidance={<p>Leave Bulk mode and inspect fresh records before trying again.</p>} />}
    <ActionButton disabled={!selected.length || bulk.locked} onClick={() => download(selected)}>Export selected</ActionButton>
    <fieldset disabled={!selected.length || bulk.locked || Boolean(blocked) || !selected.every(row => row.baseline)}>
      <fieldset disabled={loading || error !== undefined}>
        <h3>Apply changes</h3><p>Only checked fields change. Tags replace the complete set.</p>
        {hint && <p>{hint}</p>}
        {fields(changes, setField)}
        <ActionButton tone="primary" disabled={!changed.length || !valid(changes)} onClick={() => setAction('update')}>Review selected changes</ActionButton>
      </fieldset>
      <ActionButton tone="destructive" onClick={() => setAction('delete')}>Permanently delete selected</ActionButton>
    </fieldset>
    {action && <BulkConfirmation action={action} records={records} pending={mutation.isPending}
      onKeep={() => setAction(undefined)} onConfirm={() => void apply()}
      changedFields={changed.map(field => labels[field])} count={selected.length} deleteReview={reviewDelete(selected)} />}
  </section>;
}
