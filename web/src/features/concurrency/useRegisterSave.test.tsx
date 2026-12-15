import { renderHook } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { expect, it } from 'vitest';
import { createPrivateCache, resourceKey } from '../../api/query';
import { session } from '../../test/fixtures';
import { useRegisterSave } from './useRegisterSave';

it('projects complete journals into matching views only and defers unknown references', async () => {
  const cache = createPrivateCache();
  const { result } = renderHook(() => useRegisterSave(session), {
    wrapper: ({ children }) => <QueryClientProvider client={cache}>{children}</QueryClientProvider>,
  });
  const ledger = resourceKey(session, 'ledger');
  const matching = [...ledger, { category_ids: ['desk'], tag_ids: ['new', 'other'] }];
  const excluded = [...ledger, { account_ids: ['old'] }];
  const other = [...resourceKey({ ...session, entity: { ...session.entity, id: 'beta' } }, 'ledger'), {}];
  const previous = { items: [{ id: 'journal:j', receipt_count: 2, description: 'Before' }] };
  for (const key of [matching, excluded, other]) cache.setQueryData(key, previous, { updatedAt: 123 });
  cache.setQueryData(resourceKey(session, 'categories'), { items: [
    { id: 'parent', name: 'Office' }, { id: 'desk', name: 'Desk', parent_id: 'parent' }] });
  cache.setQueryData(resourceKey(session, 'accounts'), { items: [{ id: 'cash', name: 'Cash' }] });
  cache.setQueryData(resourceKey(session, 'tags'), { items: [{ id: 'new', name: 'Travel' }] });
  const line = { amount: '5.10', payee_id: '', new_payee_name: '', description: '' };
  const row = { id: 'j', txn_date: '2026-11-01', tag_ids: ['new'], description: 'Changed', baseline: 'next',
    reference: '', created_at: '', updated_at: '', postings: [
      { ...line, id: 'a', target_type: 'category', target_id: 'desk', side: 'Debit' },
      { ...line, id: 'b', target_type: 'account', target_id: 'cash', side: 'Credit' }] };
  await result.current(row);
  const projected = cache.getQueryData(matching);
  expect(projected).toMatchObject({ items: [{ description: 'Changed', tags: ['Travel'], receipt_count: 2,
    amount: '5.10', postings: [{ target: 'Office › Desk' }, { target: 'Cash' }] }] });
  expect(cache.getQueryState(matching)).toMatchObject({ dataUpdatedAt: 123, isInvalidated: true });
  expect(cache.getQueryData(excluded)).toEqual({ items: [] });
  expect(cache.getQueryData(other)).toEqual(previous);
  expect(cache.getQueryState(other)?.isInvalidated).toBe(false);
  await result.current({ ...row, tag_ids: ['other'], description: 'Pending' });
  expect(cache.getQueryData(matching)).toEqual(projected);
  expect(cache.getQueryState(resourceKey(session, 'tags'))?.isInvalidated).toBe(true);
  cache.clear();
});
