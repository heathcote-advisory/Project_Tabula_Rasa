import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { api, ApiError, type Schemas } from '../../api/client';
import { ScopeBoundary } from '../../app/ScopeBoundary';
import { session } from '../../test/fixtures';
import { MileagePage } from '../mileage/MileagePage';
import { MixedUsePage } from '../secondary/MixedUsePage';

const tag = { id: 'inspection', name: 'Inspection', active: true, created_at: '', baseline: 'tag' };
const trip: Schemas['Mileage'] = { id: 'outbound', trip_date: '2026-01-01', start_location: 'Office', destination: 'Store',
  business_purpose: 'Inspection', miles: '10.2', tag_ids: [tag.id], vehicle: 'Van', vehicle_id: 'van', notes: '',
  created_at: '', baseline: 'outbound-baseline' };
const returned: Schemas['Mileage'] = { ...trip, id: 'return', destination: 'Depot', miles: '12.7', tag_ids: [],
  baseline: 'return-baseline' };

function mount(page: React.ReactNode) {
  render(<RouterProvider router={createMemoryRouter([{ path: '/', element: <ScopeBoundary session={session}>{page}</ScopeBoundary> }])} />);
}

async function enter() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Bulk actions' }));
  await screen.findByRole('button', { name: 'Leave Bulk mode' });
  return user;
}

function mileage() {
  vi.spyOn(api, 'tags').mockResolvedValue({ items: [tag] });
  vi.spyOn(api, 'vehicles').mockResolvedValue({ items: [{ ...tag, id: 'van', name: 'Van' }] });
  vi.spyOn(api, 'mileage').mockResolvedValue({ items: [trip, returned] });
  mount(<MileagePage />);
}

afterEach(() => vi.restoreAllMocks());

it('shows shared and mixed trip values and preserves the reviewed partial draft on an uncertain result', async () => {
  mileage();
  const update = vi.spyOn(api, 'bulkUpdateMileage').mockRejectedValue(new ApiError('unavailable'));
  const user = await enter();
  for (const checkbox of screen.getAllByRole('checkbox', { name: /^Select / })) await user.click(checkbox);
  expect(screen.getByLabelText('Business purpose')).toHaveValue('Inspection');
  expect(screen.getByLabelText('Destination')).toHaveAttribute('placeholder', 'Mixed / Multiple values');
  expect(screen.getByText('Mixed / Multiple values')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Review selected changes' })).toBeDisabled();
  expect(update).not.toHaveBeenCalled();

  await user.type(screen.getByLabelText('Destination'), 'Client site');
  await user.click(screen.getByRole('button', { name: 'Review selected changes' }));
  expect(screen.getByRole('alertdialog')).toHaveTextContent('2 selected mileage trips: Destination');
  await user.click(screen.getByRole('button', { name: 'Confirm selected changes' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Leave Bulk mode and inspect fresh records');
  expect(screen.getByLabelText('Destination')).toHaveValue('Client site');
  expect(screen.getByRole('button', { name: 'Review selected changes' })).toBeDisabled();
  expect(update).toHaveBeenCalledExactlyOnceWith(session, {
    changes: { destination: 'Client site' }, record_ids: [trip.id, returned.id],
    expected: [trip, returned].map(({ id, baseline }) => ({ id, baseline })),
  });
});

it('exports only selected trips, clears selection on filter change, and requires destructive acknowledgement', async () => {
  mileage();
  const remove = vi.spyOn(api, 'bulkDeleteMileage').mockResolvedValue({ status: 'fully_applied', count: '1' });
  const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:synthetic');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const user = await enter();
  const selectTrip = () => screen.getByRole('checkbox', { name: /^Select .* Store/ });
  await user.click(selectTrip());
  await user.click(screen.getByRole('button', { name: 'Export selected' }));
  const csv = await new Promise<string>(resolve => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.readAsText(createUrl.mock.calls[0][0] as Blob);
  });
  expect(csv).toContain('"outbound"');
  expect(csv).not.toContain('"return"');
  await user.type(screen.getByLabelText('Search mileage'), 'Store');
  expect(selectTrip()).not.toBeChecked();
  await user.click(selectTrip());
  await user.click(screen.getByRole('button', { name: 'Permanently delete selected' }));
  const dialog = screen.getByRole('alertdialog');
  expect(dialog).toHaveTextContent('1 mileage trips totaling 10.2 business miles');
  const confirm = within(dialog).getByRole('button', { name: 'Confirm permanent deletion' });
  expect(confirm).toBeDisabled();
  expect(remove).not.toHaveBeenCalled();
  await user.click(within(dialog).getByRole('checkbox'));
  await user.click(confirm);
  await waitFor(() => expect(remove).toHaveBeenCalledExactlyOnceWith(session, {
    record_ids: [trip.id], expected: [{ id: trip.id, baseline: trip.baseline }],
  }));
});

const source: Schemas['MixedUse'] = {
  id: 'source', linked_transaction_id: 'projection', baseline: 'source-baseline', ledger_status: 'linked',
  total_expense: '24.60', allocated_amount: '12.30', business_use_percentage: '50', allocation_rationale: 'Work use',
  account_id: 'cash', category_id: 'office', payee_id: 'vendor', tag_ids: [tag.id], description: 'Work trip',
  reference: '', txn_date: '2026-01-01', new_payee_name: '', new_tag_name: '', recurring_schedule_id: '',
  recurring_occurrence_type: '', recurring_scheduled_date: '',
};

const other = { ...source, id: 'other', linked_transaction_id: 'other-projection', baseline: 'other-baseline',
  description: 'Equipment', payee_id: '', tag_ids: [] };

function mixedUse() {
  vi.spyOn(api, 'accounts').mockResolvedValue({ items: [] });
  vi.spyOn(api, 'categories').mockResolvedValue({ items: [{ id: 'office', name: 'Office', kind: 'Expense', baseline: 'cat' }] });
  vi.spyOn(api, 'payees').mockResolvedValue({ items: [{ ...tag, id: 'vendor', name: 'Vendor' }] });
  vi.spyOn(api, 'tags').mockResolvedValue({ items: [tag] });
  vi.spyOn(api, 'mixedUse').mockResolvedValue({ items: [source, other] });
  mount(<MixedUsePage />);
}

it('uses the shared references to reapply a category and explicitly clear mixed payees and Tags', async () => {
  mixedUse();
  const update = vi.spyOn(api, 'bulkUpdateMixedUse').mockResolvedValue({ status: 'fully_applied', count: '2' });
  const user = await enter();
  for (const checkbox of screen.getAllByRole('checkbox', { name: /^Select / })) await user.click(checkbox);
  expect(screen.getByLabelText('Category')).toHaveDisplayValue('Office');
  expect(screen.getByLabelText('Payee')).toHaveDisplayValue('Mixed / Multiple values');
  await user.click(screen.getByRole('checkbox', { name: 'Apply Category to all selected' }));
  await user.selectOptions(screen.getByLabelText('Payee'), '');
  await user.click(screen.getByRole('button', { name: 'Clear all Tags' }));
  await user.click(screen.getByRole('button', { name: 'Review selected changes' }));
  await user.click(screen.getByRole('button', { name: 'Confirm selected changes' }));
  await waitFor(() => expect(update).toHaveBeenCalledExactlyOnceWith(session, {
    record_ids: [source.id, other.id], expected: [source, other].map(({ id, baseline }) => ({ id, baseline })),
    changes: { category_id: 'office', payee_id: '', tag_ids: [] },
  }));
});

it('exports only selected mixed-use sources with their projection IDs and confirms deletion separately', async () => {
  mixedUse();
  const update = vi.spyOn(api, 'bulkUpdateMixedUse');
  const remove = vi.spyOn(api, 'bulkDeleteMixedUse').mockResolvedValue({ status: 'fully_applied', count: '1' });
  const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:synthetic');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const user = await enter();
  await user.click(screen.getByRole('checkbox', { name: /^Select .* Work trip/ }));
  await user.click(screen.getByRole('button', { name: 'Export selected' }));

  expect(createUrl).toHaveBeenCalledOnce();
  const csv = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.onerror = () => reject(reader.error);
    reader.readAsText(createUrl.mock.calls[0][0] as Blob);
  });
  const rows = csv.split('\r\n');
  expect(rows).toHaveLength(2);
  expect(rows[0]).toContain('"Source ID","Linked transaction ID"');
  expect(rows[1]).toContain('"source","projection"');
  expect(rows[1]).toContain('"Office","Vendor","24.60","50","12.30"');
  expect(csv).not.toContain('other-projection');
  expect(update).not.toHaveBeenCalled();
  expect(remove).not.toHaveBeenCalled();

  await user.click(screen.getByRole('button', { name: 'Permanently delete selected' }));
  const dialog = screen.getByRole('alertdialog');
  expect(dialog).toHaveTextContent('allocated business amount 12.30');
  const confirm = within(dialog).getByRole('button', { name: 'Confirm permanent deletion' });
  expect(confirm).toBeDisabled();
  await user.click(within(dialog).getByRole('checkbox'));
  await user.click(confirm);
  await waitFor(() => expect(remove).toHaveBeenCalledExactlyOnceWith(session, {
    record_ids: [source.id], expected: [{ id: source.id, baseline: source.baseline }],
  }));
});
