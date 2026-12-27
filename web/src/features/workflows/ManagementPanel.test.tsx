import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import { createPrivateCache } from '../../api/query';
import { EntityContext } from '../../app/context';
import { session } from '../../test/fixtures';
import { ManagementPanel } from './ManagementPanel';

afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });

function mount(id: string, actor = 'actor') {
  return render(<QueryClientProvider client={createPrivateCache()}>
    <EntityContext.Provider value={{ ...session, actor_id: actor, entity: { ...session.entity, id } }}>
      <ManagementPanel dates={{ filters: { start: '2026-01-01', end: '2026-03-31', compare_start: undefined,
        compare_end: undefined, compare_as_of: undefined }, profit: ['Quarter'], balance: [] }} />
    </EntityContext.Provider>
  </QueryClientProvider>);
}

it('loads on demand and restores named filters and purposes only for the saving business and actor', async () => {
  const user = userEvent.setup();
  const request = vi.spyOn(api, 'management').mockResolvedValue({
    stale: false, targets: [{ id: 'category:old', name: 'Historical' }],
    periods: [{ totals: { Difference: '0.00' }, categories: [], equity: [], detail: [], issues: [], aggregate: {} }],
  });
  const first = mount('alpha');
  expect(request).not.toHaveBeenCalled();
  await user.click(screen.getByText(/Detailed P&L/));
  await user.click(await screen.findByText('Category filters and default purposes'));
  await user.selectOptions(screen.getByLabelText(/^Exclude/), 'old');
  await user.selectOptions(screen.getByLabelText('Purpose for Historical'), 'Offset');
  await user.type(screen.getByLabelText('View name'), 'Operating');
  await user.click(screen.getByRole('button', { name: 'Save view' }));
  await waitFor(() => expect(request.mock.calls.at(-1)?.[2]).toEqual({
    include: [], exclude: ['old'], roles: { 'category:old': 'Offset' },
  }));
  first.unmount();
  for (const [id, actor] of [['beta', 'actor'], ['alpha', 'another']]) {
    const next = mount(id, actor);
    expect(screen.queryByText('Operating')).toBeNull();
    next.unmount();
  }
  mount('alpha');
  await user.click(screen.getByText(/Detailed P&L/));
  await user.selectOptions(screen.getByLabelText('Saved view'), 'Operating');
  expect(await screen.findByText(/Excluded: Historical/)).toBeInTheDocument();
});
