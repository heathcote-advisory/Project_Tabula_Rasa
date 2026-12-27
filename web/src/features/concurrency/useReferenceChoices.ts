import { pathChoices } from '../../components/ordering';
import { useQuery } from '@tanstack/react-query';
import { api, type Session } from '../../api/client';
import { accountQuery, resourceKey } from '../../api/query';

export function useReferenceChoices(session: Session) {
  const accounts = useQuery({ ...accountQuery(session), refetchOnWindowFocus: false });
  const categories = useQuery({ refetchOnWindowFocus: false, queryKey: resourceKey(session, 'categories'), queryFn: ({ signal }) => api.categories(session, signal) });
  const payees = useQuery({ refetchOnWindowFocus: false, queryKey: resourceKey(session, 'payees'), queryFn: ({ signal }) => api.payees(session, signal) });
  const tags = useQuery({ refetchOnWindowFocus: false, queryKey: resourceKey(session, 'tags'), queryFn: ({ signal }) => api.tags(session, signal) });
  const queries = [accounts, categories, payees, tags];
  return { accounts: pathChoices(accounts.data?.items ?? []), categories: pathChoices(categories.data?.items ?? []),
    payees: payees.data?.items ?? [], tags: tags.data?.items ?? [],
    pending: queries.some(query => query.isPending),
    refresh: () => Promise.all(queries.map(query => query.refetch())),
    refreshing: queries.some(query => query.isFetching),
    refreshFailed: queries.some(query => query.isRefetchError),
    error: queries.find(query => query.isLoadingError)?.error,
  };
}

// Match historical-reference eligibility at the domain mutation boundary.
export function activeChoices<T extends { id: string; name: string; active: boolean }>(rows: T[], retainedIds: (string | undefined)[] = []) {
  return rows.filter(row => row.active || retainedIds.includes(row.id))
    .map(row => ({ ...row, name: row.active ? row.name : `${row.name} (inactive)` }));
}
