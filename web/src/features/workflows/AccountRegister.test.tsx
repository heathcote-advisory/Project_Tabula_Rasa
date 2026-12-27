import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import { api, ApiError, type Schemas } from '../../api/client';
import { createTestRouter } from '../../app/router';
import { session } from '../../test/fixtures';

function item(n: number): Schemas['RegisterItem'] {
  return { debit: '1.00', credit: '0.00', change: '1.00', balance: n + '.00', counterparts: ['Sales'],
    source: { id: String(n), record_id: String(n), entry_type: 'transaction', txn_date: '2026-01-01',
      kind: 'Income', amount: '1.00', account: 'Cash', to_account: '', category: 'Sales', payee: '',
      tags: [], description: 'Deposit ' + n, reference: '', receipt_count: 0, postings: [], source_type: '', recurring_schedule_id: '' } };
}
const data = { path: 'Cash', has_children: true, opening: '0.00', change: '51.00', closing: '51.00',
  items: Array.from({ length: 51 }, (_, i) => item(i + 1)) };

beforeEach(() => {
  vi.spyOn(api, 'session').mockResolvedValue(session);
  vi.spyOn(api, 'entities').mockResolvedValue({ items: [session.entity] });
});

it('opens by account ID and keeps posted balances across pages, reverse order and search', async () => {
  vi.spyOn(api, 'accounts').mockResolvedValue({ items: [{ id: 'bank', name: 'Cash', type: 'Bank',
    classification: 'Asset', opening_balance: '0.00', active: true, parent_id: '', baseline: 'b', created_at: '' }] });
  const read = vi.spyOn(api, 'accountRegister').mockResolvedValue(data);
  render(<RouterProvider router={createTestRouter(['/accounts'])} />);
  await userEvent.click(await screen.findByRole('link', { name: 'View register for Cash' }));
  const table = await screen.findByRole('region', { name: 'Account register' });
  expect(read).toHaveBeenCalledWith(session, 'bank', expect.objectContaining({ include_subaccounts: false }), expect.anything());
  expect(within(table).queryByText('Deposit 51')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(within(table).getByText('51.00')).toBeVisible();
  await userEvent.click(screen.getByLabelText('Newest first'));
  expect(within(table).getAllByRole('row')[1]).toHaveTextContent('Deposit 51');
  await userEvent.type(screen.getByLabelText('Search entries'), 'Deposit 42');
  expect(within(table).getAllByRole('row')).toHaveLength(2);
  expect(within(table).getByText('42.00')).toBeVisible();
  expect(screen.getByText('Closing balance').nextSibling).toHaveTextContent('51.00');
  expect(read).toHaveBeenCalledTimes(1);
  await userEvent.click(screen.getByLabelText('Include subaccounts'));
  expect(read).toHaveBeenLastCalledWith(session, 'bank', expect.objectContaining({ include_subaccounts: true }), expect.anything());
  fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-01-04' } });
  fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-01-02' } });
  expect(screen.getByRole('alert')).toHaveTextContent('From must be on or before To');
  expect(screen.queryByText('Closing balance')).toBeNull();
});

it('opens all journal lines including repeated targets and zero amounts and loads the original ID', async () => {
  const split = item(1);
  split.source = { ...split.source, entry_type: 'journal', kind: 'Journal', id: 'journal:1',
    postings: ['0.30', '0.70', '0.00', '1.00'].map((amount, index) => ({
      target: index === 3 ? 'Sales' : 'Cash', amount, side: index < 2 ? 'Debit' : 'Credit', description: '', payee: '' })) };
  vi.spyOn(api, 'accountRegister').mockResolvedValue({ ...data, items: [split] });
  const open = vi.spyOn(api, 'journal').mockRejectedValue(new ApiError('not_found'));
  render(<RouterProvider router={createTestRouter(['/accounts/bank/register'])} />);
  await userEvent.click(await screen.findByRole('button', { name: /Open Journal/ }));
  const table = screen.getByRole('region', { name: 'Account register' });
  expect(within(table).getAllByText('Cash')).toHaveLength(3);
  expect(screen.getByText('Posting 3').closest('tr')?.cells[4]).toHaveTextContent('0.00');
  await userEvent.click(screen.getByRole('button', { name: 'Edit journal' }));
  expect(open).toHaveBeenCalledWith(session, '1', expect.anything());
  expect(await screen.findByRole('alert')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Back to register' }));
  expect(await screen.findByRole('button', { name: /Open Journal/ })).toBeVisible();
});

it('preserves the open source during refresh and hides stale balances on failure', async () => {
  let fail!: (error: Error) => void;
  vi.spyOn(api, 'accountRegister').mockResolvedValueOnce({ ...data, items: [item(1)] })
    .mockImplementationOnce(() => new Promise((_, reject) => { fail = reject; }));
  render(<RouterProvider router={createTestRouter(['/accounts/bank/register'])} />);
  await userEvent.click(await screen.findByRole('button', { name: /Open Income/ }));
  await userEvent.click(screen.getByRole('button', { name: 'Refresh register' }));
  expect(await screen.findByText(/Showing previous balances/)).toBeVisible();
  expect(screen.getByRole('button', { name: /Close Income/ })).toBeVisible();
  expect(screen.getByText('Closing balance')).toBeVisible();
  fail(new ApiError('not_found'));
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.queryByText('Closing balance')).toBeNull();
});

it('reloads the register after returning from the original transaction editor', async () => {
  const first = item(1);
  const read = vi.spyOn(api, 'accountRegister')
    .mockResolvedValueOnce({ ...data, items: [first] })
    .mockResolvedValue({ ...data, closing: '72.00', items: [{ ...first, balance: '72.00' }] });
  const detail = vi.spyOn(api, 'transaction').mockResolvedValue({
    id: '1', txn_date: '2026-01-01', kind: 'Income', amount: '1.00', account_id: 'bank',
    to_account_id: '', category_id: 'sales', payee_id: '', tag_ids: [], description: 'Original memo',
    reference: '', created_at: 'now', baseline: 'original', source_type: '', recurring_schedule_id: '' });
  vi.spyOn(api, 'accounts').mockResolvedValue({ items: [] });
  vi.spyOn(api, 'categories').mockResolvedValue({ items: [] });
  vi.spyOn(api, 'payees').mockResolvedValue({ items: [] });
  vi.spyOn(api, 'tags').mockResolvedValue({ items: [] });
  render(<RouterProvider router={createTestRouter(['/accounts/bank/register'])} />);
  await userEvent.click(await screen.findByRole('button', { name: /Open Income/ }));
  await userEvent.click(screen.getByRole('button', { name: 'Edit transaction' }));
  expect(await screen.findByDisplayValue('Original memo')).toBeVisible();
  expect(detail).toHaveBeenCalledWith(session, '1', expect.anything());
  await userEvent.click(screen.getByRole('button', { name: 'Back to records' }));
  await waitFor(() => expect(screen.getByText('Closing balance').nextSibling).toHaveTextContent('72.00'));
  expect(read).toHaveBeenCalledTimes(2);
});
