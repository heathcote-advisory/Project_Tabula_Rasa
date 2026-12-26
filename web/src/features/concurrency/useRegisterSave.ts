import { useQueryClient } from '@tanstack/react-query';
import type { api, Schemas, Session } from '../../api/client';
import { resourceKey } from '../../api/query';
import { journalTotals } from '../workflows/journalDraft';

type Saved = Schemas['Transaction'] | Schemas['Journal'];
type Filters = NonNullable<Parameters<typeof api.ledger>[1]>;
type List = Schemas['LedgerList'];

function matches(row: Saved, filters: Filters) {
  const targets = 'postings' in row ? row.postings : [
    { target_type: 'account', target_id: row.account_id },
    { target_type: 'account', target_id: row.to_account_id },
    { target_type: 'category', target_id: row.category_id },
  ];
  return (!filters.start || row.txn_date >= filters.start) && (!filters.end || row.txn_date <= filters.end)
    && (!filters.kind || filters.kind === 'All' || filters.kind === ('postings' in row ? 'Journal' : row.kind))
    && (!filters.tag_ids?.length || row.tag_ids?.some(id => filters.tag_ids?.includes(id)))
    && (!(filters.account_ids?.length || filters.category_ids?.length) || targets.some(line =>
      (line.target_type === 'account' ? filters.account_ids : filters.category_ids)?.includes(line.target_id)));
}

export function useRegisterSave(session: Session) {
  const cache = useQueryClient();
  return async function saved<T extends Saved>(row: T) {
    const queryKey = resourceKey(session, 'ledger');
    await cache.cancelQueries({ queryKey });
    const missing = new Set<string>();
    function label(resource: string, id: string) {
      if (!id) return '';
      const items = cache.getQueryData<{ items: { id: string; name: string; parent_id?: string }[] }>(
        resourceKey(session, resource))?.items;
      const names: string[] = [];
      const seen = new Set<string>();
      for (let key = id; key;) {
        const item = items?.find(choice => choice.id === key);
        if (!item || seen.has(key)) { missing.add(resource); break; }
        seen.add(key);
        names.unshift(item.name);
        key = item.parent_id ?? '';
      }
      return names.join(' › ');
    }
    const common = { txn_date: row.txn_date, description: row.description, reference: row.reference,
      tags: (row.tag_ids ?? []).map(id => label('tags', id)) };
    const patch = 'postings' in row ? {
      ...common, account: 'Multiple accounts · ' + row.postings.length + ' postings',
      amount: journalTotals(row.postings).debit,
      postings: row.postings.map(line => ({ side: line.side, amount: line.amount, description: line.description,
        target: label(line.target_type === 'account' ? 'accounts' : 'categories', line.target_id),
        payee: label('payees', line.payee_id) })),
    } : { ...common, kind: row.kind, amount: row.amount, account: label('accounts', row.account_id),
      to_account: label('accounts', row.to_account_id), category: label('categories', row.category_id),
      payee: label('payees', row.payee_id), recurring_schedule_id: row.recurring_schedule_id };
    // Only existing rows carry receipt metadata. Newly matching views need a server projection.
    const id = 'postings' in row ? 'journal:' + row.id : row.id;
    for (const [key, data] of cache.getQueriesData<List>({ queryKey })) {
      if (!data?.items.some(item => item.id === id)) continue;
      const keep = matches(row, key[queryKey.length] as Filters);
      if (keep && missing.size) continue;
      const items = keep ? data.items.map(item => item.id === id ? { ...item, ...patch } : item)
        : data.items.filter(item => item.id !== id);
      cache.setQueryData(key, { items }, { updatedAt: cache.getQueryState(key)?.dataUpdatedAt });
    }
    await cache.invalidateQueries({ queryKey, refetchType: 'none' });
    for (const resource of missing) void cache.invalidateQueries({ queryKey: resourceKey(session, resource) });
    return row;
  };
}
