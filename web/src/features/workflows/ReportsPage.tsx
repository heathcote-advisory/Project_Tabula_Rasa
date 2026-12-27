import { compareRank, compareText, hierarchy } from '../../components/ordering';
import { HierarchyName } from '../../components/HierarchyName';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api, type Schemas } from '../../api/client';
import { resourceKey } from '../../api/query';
import { useEntity } from '../../app/context';
import { ErrorNotice, LoadingState, Notice } from '../../components/States';
import { ActionButton, PageHeader, SectionHeader, TableRegion } from '../../components/VisualPrimitives';
import { ManagementPanel } from './ManagementPanel';
import { ReportControls } from './ReportControls';
import { Statement } from './Statement';
import { reportDates, type ReportOptions } from './reportDates';

// Decimal strings stay intact. Styling never computes or rounds accounting values.
const isZero = (value: string) => /^-?0(?:\.0+)?$/.test(value);

function Metric({ label, value, signed = false }: { label: string; value?: string | null; signed?: boolean }) {
  const tone = value == null ? 'metric-unavailable' : !signed || isZero(value) ? ''
    : value.startsWith('-') ? 'metric-negative' : 'metric-positive';
  return <div><dt>{label}</dt><dd className={'amount ' + tone}>{value ?? '—'}</dd>{value == null && <span className="metric-context">Unavailable</span>}</div>;
}

type BalanceRows = Schemas['BalanceSheet']['assets'];

function nonzeroBranches(rows: BalanceRows) {
  const byId = new Map(rows.map(row => [row.id, row]));
  const visible = new Set<string>();
  for (const row of rows) {
    if (isZero(row.direct_balance) && isZero(row.rollup_balance)) continue;
    for (let id = row.id; id && !visible.has(id); id = byId.get(id)?.parent_id ?? '') visible.add(id);
  }
  return rows.filter(row => visible.has(row.id));
}

function StatementTable({ title, rows, showZero }: { title: string; rows: BalanceRows; showZero: boolean }) {
  const visible = showZero ? rows : nonzeroBranches(rows);
  return <TableRegion label={title}><table><caption>{title}</caption><thead><tr>
    <th scope="col">Account</th><th scope="col" className="amount">Direct balance</th><th scope="col" className="amount">Including children</th>
  </tr></thead><tbody>{visible.length ? hierarchy(visible).map(({ row, depth, parent }) => <tr key={row.id}><th scope="row" className="tableText"><HierarchyName name={row.name} depth={depth} parent={parent} /></th>
    <td className="amount">{row.direct_balance ?? '—'}</td><td className="amount">{row.rollup_balance ?? '—'}</td></tr>)
    : <tr><td colSpan={3} className="tableEmpty">{rows.length ? 'No nonzero balances' : 'No accounts'} in {title}.</td></tr>}</tbody></table></TableRegion>;
}

export function ReportsPage({ dashboard = false }: { dashboard?: boolean }) {
  const session = useEntity();
  const [showZero, setShowZero] = useState(false);
  const [options, setOptions] = useState<ReportOptions>({ period: 'Custom', mode: 'None', anchor: '', amount: true, percent: true });
  const dates = reportDates(options);
  const filters = { ...dates?.filters, details: !dashboard || undefined };
  const currency = session.entity.currency_code;
  const query = useQuery({ enabled: !!dates, queryKey: [...resourceKey(session, 'reports'), filters],
    queryFn: ({ signal }) => api.reports(session, filters, signal) });
  const report = query.data;
  const statements = report?.statements;
  const priorDifference = statements?.balance_sheet.at(-1)?.comparison;
  const difference = report?.balance_sheet.difference;
  const balanced = difference != null && isZero(difference);
  return <><PageHeader title={dashboard ? 'Dashboard' : 'Reports'} description={<>Bookkeeping summary for {session.entity.name}.</>}
    actions={dashboard && <><Link to="/transactions" className="button">View ledger</Link><Link to="/accounts" className="button action-secondary">Set up accounts</Link></>} />
    {dashboard && !session.trusted_development && <section aria-label="Ledger next actions"><h2>Your ledger is ready</h2>
      <p>Review your accounts and opening balances, then open your ledger. An empty ledger is ready to use.</p>
      <div className="actions"><Link className="button" to="/accounts">Review accounts</Link>
        {session.capabilities.includes('bookkeeping:write') && <Link className="button" to="/transactions/new">Add a transaction</Link>}
        <Link className="button" to="/transactions">Open ledger</Link><Link className="button" to="/business/members">Business &amp; members</Link></div>
    </section>}
    <section className="surface periodControls" aria-label="Report period"><SectionHeader title="Report period"
      description="From and To include both dates. The balance sheet uses To as its as-of date; current account balances always cover all dates." />
      <ReportControls options={options} update={setOptions} dashboard={dashboard} currency={currency} />
    </section>
    {!dashboard && <ManagementPanel key={JSON.stringify([session.cache_scope, session.entity.id])} dates={dates} />}
    {!dates ? <p role="alert">Choose a valid period and comparison end date. Each start must be on or before its end.</p>
      : query.isPending ? <LoadingState label="Loading reports…" /> : query.isError ? <ErrorNotice operation="read" error={query.error} onReview={() => void query.refetch()} /> : report && <div className="reportSections">
      {statements && <div className="actions"><ActionButton onClick={() => window.print()}>Print statements</ActionButton></div>}
      <section aria-label="Profit and loss" className="reportSection"><SectionHeader title="Profit and loss"
        description={<>Inclusive period: {filters.start || 'All prior dates'} through {filters.end || 'latest date'}. Transfers and mileage do not affect income or expenses.</>} />
        <dl className="metrics reportMetrics"><Metric label="Income" value={report.profit_loss.income} /><Metric label="Expenses" value={report.profit_loss.expenses} />
          <Metric label="Net income" value={report.profit_loss.net} signed /></dl>
        {statements && <Statement title="Profit and loss" lines={statements.profit_loss} dates={dates.profit} options={options} currency={currency} />}
      </section>
      <section aria-label="Balance sheet" className="reportSection"><SectionHeader title="Balance sheet"
        description={<>As of {filters.end || 'latest date'}, including opening balances and current earnings. From does not limit this statement.</>} />
        <dl className="metrics reportMetrics"><Metric label="Assets" value={report.balance_sheet.total_assets} /><Metric label="Liabilities" value={report.balance_sheet.total_liabilities} />
          <Metric label="Equity" value={report.balance_sheet.total_equity} /><Metric label="Current earnings" value={report.balance_sheet.current_earnings} signed />
          <Metric label="Assets − Liabilities − Equity" value={difference} /></dl>
        {difference == null ? <Notice severity="error" title="Balance check unavailable" urgent={false}>
          <p>Accounting-equation status is unavailable.</p></Notice>
          : balanced ? <p role="status" className="notice success">Assets = Liabilities + Equity.</p>
            : <Notice severity="warning" title="Balance sheet needs review"><p>The balance sheet has a difference of {difference}. Review opening balances and ledger entries.</p></Notice>}
        {priorDifference != null && <p className="notice">{dates?.balance[1]} · {/^-?0(\.0+)?$/.test(priorDifference)
          ? 'Assets = Liabilities + Equity.' : 'Review the comparison balance sheet. Difference ' + priorDifference}</p>}
        {dashboard && !statements && <label>
          <input type="checkbox" checked={showZero} onChange={event => setShowZero(event.target.checked)} /> Show zero balances
        </label>}
        {statements ? <Statement title="Balance sheet" lines={statements.balance_sheet} dates={dates.balance} options={options} currency={currency} />
          : <>
            <StatementTable showZero={!dashboard || showZero} title="Assets" rows={report.balance_sheet.assets} />
            <StatementTable showZero={!dashboard || showZero} title="Liabilities" rows={report.balance_sheet.liabilities} />
            <StatementTable showZero={!dashboard || showZero} title="Equity" rows={report.balance_sheet.equity} />
          </>}
      </section>
      <section aria-label="All-date balances" className="reportSection"><SectionHeader title="Current account balances"
        description="All dates, including opening balances and inactive accounts. These balances are independent of the selected report period." />
        <TableRegion label="Current account balances"><table><caption>Current account balances · all dates</caption><thead><tr><th scope="col">Account</th><th scope="col">Classification</th><th scope="col">Status</th><th scope="col" className="amount">Ledger balance</th></tr></thead>
          <tbody>{report.account_balances.length ? hierarchy(report.account_balances, (a, b) => compareRank(a.classification, b.classification, ['Asset', 'Liability', 'Equity']) || compareText(a.name, b.name)).map(({ row, depth, parent }) => <tr key={row.id}><th scope="row" className="tableText"><HierarchyName name={row.name} depth={depth} parent={parent} /></th><td>{row.classification}</td><td>{row.active ? 'Active' : 'Inactive'}</td><td className="amount">{row.balance ?? '—'}</td></tr>)
            : <tr><td colSpan={4} className="tableEmpty">No account balances. <Link to="/accounts">Review accounts</Link> or <Link to="/transactions">open the ledger</Link>.</td></tr>}</tbody></table></TableRegion>
      </section>
    </div>}
  </>;
}
