import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api, type Schemas } from '../../api/client';
import { resourceKey } from '../../api/query';
import { useEntity } from '../../app/context';
import { DateRangeFields } from '../../components/DateRangeFields';
import { FilterPanel } from '../../components/FilterPanel';
import { EmptyState, ErrorNotice, LoadingState } from '../../components/States';
import { ActionButton, PageHeader, TableRegion } from '../../components/VisualPrimitives';
import { JournalEditor, TransactionEditor } from '../concurrency/BookkeepingEditors';
import { matchesLedgerSearch } from './ledgerSearch';

type Source = Schemas['LedgerItem'];
const pageSize = 50;

function signed(value: string) {
  return value.startsWith('-') || /^0[.]00$/.test(value) ? value : '+' + value;
}

function SourceEditor({ source, close }: { source: Source; close: () => void }) {
  const session = useEntity();
  const record = useQuery<Schemas['Transaction'] | Schemas['Journal']>({
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    queryKey: [...resourceKey(session, 'register-source'), source.entry_type, source.record_id],
    gcTime: 0,
    queryFn: ({ signal }) => source.entry_type === 'journal'
      ? api.journal(session, source.record_id, signal) : api.transaction(session, source.record_id, signal),
  });
  if (record.isPending) return <LoadingState label="Loading entry…" />;
  if (record.isError) return <><ErrorNotice error={record.error} operation="read" onReview={() => void record.refetch()} />
    <ActionButton onClick={close}>Back to register</ActionButton></>;
  return 'postings' in record.data ? <JournalEditor row={record.data} onClose={close} />
    : <TransactionEditor row={record.data} onClose={close} />;
}

function RegisterRow({ item, edit }: { item: Schemas['RegisterItem']; edit: (source: Source) => void }) {
  const session = useEntity();
  const row = item.source;
  const [expanded, setExpanded] = useState(false);
  const journal = row.entry_type === 'journal';
  return <tbody className={expanded ? 'journalGroup' : undefined}>
    <tr>
      <td>{row.txn_date}</td>
      <th scope="row"><ActionButton aria-expanded={expanded} onClick={() => setExpanded(!expanded)}
        aria-label={(expanded ? 'Close ' : 'Open ') + row.kind + ' · ' + row.txn_date + ' · ' + (row.reference || row.record_id)}>
        {expanded ? '▾' : '▸'} {row.kind}</ActionButton>{row.recurring_schedule_id && <span className="recordBadge">Recurring</span>}</th>
      <td className="tableText">{row.reference}</td>
      <td className="tableText">{[row.payee, row.description].filter(Boolean).join(' · ')}</td>
      <td className="tableText">{item.counterparts.join(' · ') || (row.to_account ? row.account + ' → ' + row.to_account : 'Within selection')}</td>
      <td className="amount">{item.debit}</td><td className="amount">{item.credit}</td>
      <td className="amount">{signed(item.change)}</td><td className="amount">{item.balance}</td>
    </tr>
    {expanded && <>
      <tr className="postingRow"><td colSpan={9}>
        <strong>{journal ? 'Journal' : 'Transaction'} · {row.record_id}</strong>
        {!journal && <p>{row.account}{row.to_account && ' → ' + row.to_account} · {row.category || row.kind} · {row.amount}</p>}
        {row.tags.length > 0 && <p>Tags · {row.tags.join(', ')}</p>}
        {row.source_type === 'mixed_use_expense' ? <Link to="/mixed-use">Manage mixed-use expense</Link>
          : row.source_type === 'depreciation' ? <Link to="/assets">Manage in Assets</Link>
          : !row.source_type && session.capabilities.includes('bookkeeping:write') &&
            <ActionButton onClick={() => edit(row)}>{journal ? 'Edit journal' : 'Edit transaction'}</ActionButton>}
      </td></tr>
      {row.postings.map((line, index) => <tr className="postingRow" key={index}>
        <th scope="row" colSpan={3}>Posting {index + 1}</th>
        <td className="tableText">{[line.payee, line.description].filter(Boolean).join(' · ')}</td>
        <td className="tableText">{line.target}</td>
        <td className="amount">{line.side === 'Debit' && line.amount}</td>
        <td className="amount">{line.side === 'Credit' && line.amount}</td><td colSpan={2} />
      </tr>)}
    </>}
  </tbody>;
}

export function AccountRegister() {
  const { accountId = '' } = useParams();
  return <RegisterView key={accountId} accountId={accountId} />;
}

function RegisterView({ accountId }: { accountId: string }) {
  const session = useEntity();
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [include, setInclude] = useState(false);
  const [search, setSearch] = useState('');
  const [reverse, setReverse] = useState(false);
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<Source>();
  const invalid = Boolean(start && end && start > end);
  const filters = { start: start || undefined, end: end || undefined, include_subaccounts: include };
  const query = useQuery({
    queryKey: [...resourceKey(session, 'account-register'), accountId, filters],
    queryFn: ({ signal }) => api.accountRegister(session, accountId, filters, signal),
    enabled: !invalid && !selected,
    staleTime: 0,
    gcTime: 0,
  });
  if (selected) return <SourceEditor source={selected} close={() => setSelected(undefined)} />;
  const data = query.data;
  const rows = data?.items.filter(item => matchesLedgerSearch(item.source, search)) ?? [];
  if (reverse) rows.reverse();
  const pages = Math.ceil(rows.length / pageSize);
  const current = Math.max(0, Math.min(page, pages - 1));
  return <>
    <PageHeader title={data?.path ?? 'Account register'} description={'Account register · ' + session.entity.currency_code}
      actions={<><Link to="/accounts" className="button action-secondary">Back to accounts</Link>
        <ActionButton disabled={invalid || query.isFetching} onClick={() => void query.refetch()}>Refresh register</ActionButton></>} />
    <FilterPanel name="account-register" title="Register filters" label="Register filters"
      summary={[start && 'From ' + start, end && 'To ' + end, !start && !end && 'Full history',
        include ? 'Including subaccounts' : 'Direct postings', reverse ? 'Newest first' : 'Oldest first', search].filter(Boolean).join(' · ')}>
      <div className="formGrid">
        <DateRangeFields prefix="register" start={start} end={end}
          onStart={value => { setStart(value); setPage(0); }} onEnd={value => { setEnd(value); setPage(0); }} />
        <label>Search entries<input type="search" value={search} onChange={event => { setSearch(event.target.value); setPage(0); }} /></label>
      </div>
      <div className="actions">
        {(data?.has_children || include) && <label><input type="checkbox" checked={include}
          onChange={event => { setInclude(event.target.checked); setPage(0); }} /> Include subaccounts</label>}
        <label><input type="checkbox" checked={reverse} onChange={event => { setReverse(event.target.checked); setPage(0); }} /> Newest first</label>
        <ActionButton onClick={() => { setStart(''); setEnd(''); setInclude(false); setSearch(''); setReverse(false); setPage(0); }}>Clear filters</ActionButton>
      </div>
    </FilterPanel>
    {invalid ? <p role="alert">From must be on or before To.</p>
      : query.isError ? <ErrorNotice error={query.error} operation="read" onReview={() => void query.refetch()} />
      : !data ? <LoadingState label="Loading account register…" /> : <>
        {query.isFetching && <p role="status">Refreshing register… Showing previous balances.</p>}
        <dl className="metrics reportMetrics">
          <div><dt>Opening balance</dt><dd className="amount">{data.opening}</dd></div>
          <div><dt>Period change</dt><dd className="amount">{signed(data.change)}</dd></div>
          <div><dt>Closing balance</dt><dd className="amount">{data.closing}</dd></div>
        </dl>
        {search.trim() && <p>Balances include all entries in the period, including those hidden by search.</p>}
        {!rows.length ? <EmptyState title="No matching entries">Clear filters to see the full history.</EmptyState> : <>
          <TableRegion label="Account register"><table className="ledgerTable">
            <caption>Open an entry by selecting its type.</caption>
            <thead><tr>{['Date', 'Type', 'Reference', 'Payee or memo', 'Counterpart', 'Debit', 'Credit', 'Change', 'Running balance']
              .map((title, index) => <th scope="col" className={index >= 5 ? 'amount' : undefined} key={title}>{title}</th>)}</tr></thead>
            {rows.slice(current * pageSize, (current + 1) * pageSize).map(item =>
              <RegisterRow key={item.source.id} item={item} edit={setSelected} />)}
          </table></TableRegion>
          {pages > 1 && <div className="actions">
            <ActionButton disabled={!current} onClick={() => setPage(current - 1)}>Previous</ActionButton>
            <span role="status">Page {current + 1} of {pages}</span>
            <ActionButton disabled={current + 1 >= pages} onClick={() => setPage(current + 1)}>Next</ActionButton>
          </div>}
        </>}
      </>}
  </>;
}
