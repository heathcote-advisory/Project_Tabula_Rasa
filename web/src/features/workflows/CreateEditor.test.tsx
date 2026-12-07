import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { api, ApiError, type Schemas } from '../../api/client';
import { ScopeBoundary } from '../../app/ScopeBoundary';
import { session } from '../../test/fixtures';
import { TextField } from '../concurrency/Fields';
import { CreateEditor } from './CreateEditor';
import { JournalCreateEditor } from './EntryCreators';

vi.mock('../concurrency/useReferenceChoices', async importOriginal => ({
  ...await importOriginal<typeof import('../concurrency/useReferenceChoices')>(),
  useReferenceChoices: () => ({ pending: false,
    accounts: [{ id: 'cash', name: 'Cash', active: true }],
    categories: [{ id: 'office', name: 'Office', kind: 'Expense' }],
    payees: [{ id: 'vendor', name: 'Vendor', active: true }],
    tags: [{ id: 'job', name: 'Job', active: true }, { id: 'tax', name: 'Tax', active: true }] }),
}));

it('edits journal copy metadata and creates a posting payee on save', async () => {
  const draft: Schemas['JournalChanges'] = {
    txn_date: '2026-10-04', description: 'Adjustment', reference: 'REF', tag_ids: ['job'],
    postings: [
      { id: 'copy-debit', target_type: 'category', target_id: 'office', side: 'Debit',
        amount: '10.00', payee_id: 'vendor', new_payee_name: '', description: '' },
      { id: 'copy-credit', target_type: 'account', target_id: 'cash', side: 'Credit',
        amount: '10.00', payee_id: '', new_payee_name: '', description: '' },
    ],
  };
  const create = vi.spyOn(api, 'createJournal').mockResolvedValue({
    ...draft, id: 'copy', baseline: 'fresh', created_at: 'now', updated_at: 'now',
  });
  const router = createMemoryRouter([{ path: '/', element: <ScopeBoundary session={session}>
    <JournalCreateEditor draft={draft} onClose={() => {}} />
  </ScopeBoundary> }]);
  render(<RouterProvider router={router} />);
  await userEvent.click(screen.getByRole('button', { name: 'Back to records' }));
  expect(screen.getByRole('alertdialog', { name: 'Discard draft' })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
  await userEvent.type(screen.getByLabelText('Reference'), '-COPY');
  await userEvent.deselectOptions(screen.getByLabelText('Tags'), 'job');
  await userEvent.selectOptions(screen.getByLabelText('Tags'), 'tax');
  await userEvent.type(screen.getAllByLabelText('New payee name (optional)')[0], 'New Vendor');
  expect(screen.getAllByLabelText('Payee / customer')[0]).toHaveValue('');
  await userEvent.click(screen.getByRole('button', { name: 'Save journal copy' }));
  expect(await screen.findByText('Journal copied.')).toBeVisible();
  expect(create).toHaveBeenCalledWith(session, {
    ...draft, entry_id: expect.any(String), reference: 'REF-COPY', tag_ids: ['tax'],
    postings: [{ ...draft.postings[0], payee_id: '', new_payee_name: 'New Vendor' }, draft.postings[1]],
  });
  create.mockRestore();
});

it('retains a create identity and draft after uncertain failure, and advances them after confirmation', async () => {
  const create = vi.fn().mockRejectedValueOnce(new ApiError('unavailable')).mockResolvedValue(undefined);
  const router = createMemoryRouter([{ path: '/', element: <ScopeBoundary session={session}>
    <CreateEditor title="Save entry" initial={() => ({ description: '' })} create={create} onClose={() => {}}
      fields={form => <TextField form={form} name="description" label="Memo" />} />
  </ScopeBoundary> }]);
  render(<RouterProvider router={router} />);
  await userEvent.type(screen.getByLabelText('Memo'), 'Preserved draft');
  await userEvent.click(screen.getByRole('button', { name: 'Save entry' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Your draft is preserved');
  expect(screen.getByLabelText('Memo')).toHaveValue('Preserved draft');
  expect(create).toHaveBeenCalledTimes(1);
  const firstIdentity = create.mock.calls[0][1];
  await userEvent.click(screen.getByRole('button', { name: 'Save entry' }));
  expect(await screen.findByRole('status')).toHaveTextContent('Record created.');
  expect(create.mock.calls[1][1]).toBe(firstIdentity);
  expect(screen.getByLabelText('Memo')).toHaveValue('');
  await userEvent.type(screen.getByLabelText('Memo'), 'Next record');
  await userEvent.click(screen.getByRole('button', { name: 'Save entry' }));
  await waitFor(() => expect(create).toHaveBeenCalledTimes(3));
  expect(create.mock.calls[2][1]).not.toBe(firstIdentity);
});

it('preserves a draft on a closed-period rejection and explains the authorized correction path', async () => {
  const create = vi.fn().mockRejectedValue(new ApiError('period_closed'));
  const router = createMemoryRouter([{ path: '/', element: <ScopeBoundary session={session}>
    <CreateEditor title="Save entry" initial={() => ({ description: '' })} create={create} onClose={() => {}}
      fields={form => <TextField form={form} name="description" label="Memo" />} />
  </ScopeBoundary> }]);
  render(<RouterProvider router={router} />);
  await userEvent.type(screen.getByLabelText('Memo'), 'Preserved correction draft');
  await userEvent.click(screen.getByRole('button', { name: 'Save entry' }));
  const failure = await screen.findByRole('alert');
  expect(failure).toHaveTextContent('This accounting month is closed. Your draft is preserved.');
  expect(failure).toHaveTextContent('authorized reversal in an open month');
  expect(failure).toHaveTextContent('ask the Owner to unlock');
  expect(screen.getByLabelText('Memo')).toHaveValue('Preserved correction draft');
  expect(screen.queryByText('Record created.')).not.toBeInTheDocument();
  expect(create).toHaveBeenCalledTimes(1);
});
