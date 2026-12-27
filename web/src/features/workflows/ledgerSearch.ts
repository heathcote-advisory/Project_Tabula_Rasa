import type { Schemas } from '../../api/client';

export function matchesLedgerSearch(row: Schemas['LedgerItem'], search: string) {
  return !search.trim() || [row.kind, row.account, row.to_account, row.category, row.payee, ...row.tags,
    row.description, row.reference, row.id, row.record_id, ...row.postings.flatMap(line => [line.target, line.payee, line.description])]
    .some(text => text.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
}
