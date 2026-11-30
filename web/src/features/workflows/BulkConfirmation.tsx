import { useState, type ReactNode } from 'react';
import { ConfirmationDialog } from '../../components/ConfirmationDialog';

export function BulkConfirmation({ action, records, deleteReview, changedFields, count, pending, onKeep, onConfirm }: {
  action: 'update' | 'delete'; records: string; deleteReview: ReactNode; changedFields: string[]; count: number;
  pending: boolean; onKeep: () => void; onConfirm: () => void;
}) {
  const [acknowledged, setAcknowledged] = useState(false);
  const deleting = action === 'delete';
  return <ConfirmationDialog title={deleting ? `Permanently delete selected ${records}` : `Apply changes to selected ${records}`}
    keepLabel="Keep reviewing" confirmLabel={deleting ? 'Confirm permanent deletion' : 'Confirm selected changes'}
    confirmTone={deleting ? 'destructive' : 'primary'} confirmDisabled={deleting && !acknowledged}
    pending={pending} onKeep={onKeep} onConfirm={onConfirm}>
    {deleting ? <>{deleteReview}
      <label><input type="checkbox" checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} /> I understand that this cannot be undone.</label>
    </> : <>Apply these fields to {count} selected {records}: {changedFields.join(', ')}.</>}
  </ConfirmationDialog>;
}
