import { Fragment, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api, type Schemas } from '../../api/client';
import { resourceKey } from '../../api/query';
import { useEntity } from '../../app/context';
import { ErrorNotice, LoadingState } from '../../components/States';
import { ActionButton, TableRegion } from '../../components/VisualPrimitives';
import type { reportDates } from './reportDates';

type Rules = Schemas['ManagementRules'];
type Line = Schemas['ManagementLine'];
type Purpose = Line['role'];
type Period = Schemas['ManagementPeriod'];
type View = { name: string; rules: Rules };
const empty: Rules = { include: [], exclude: [], roles: {} };
const categoryRoles: Purpose[] = ['Realized', 'Unrealized', 'Offset', 'Closing'];
const equityRoles: Purpose[] = [...categoryRoles, 'Contribution', 'Distribution', 'Transfer',
  'Realized allocation', 'Unrealized allocation', 'Special allocation', 'Other'];

function readViews(key: string): View[] {
  try {
    const data = JSON.parse(localStorage.getItem(key) ?? '[]');
    return data.filter((v: View) => typeof v?.name === 'string' &&
      [v.rules?.include, v.rules?.exclude].every(ids => Array.isArray(ids) && ids.every(id => typeof id === 'string')) &&
      v.rules?.roles && typeof v.rules.roles === 'object' && Object.values(v.rules.roles).every(role => equityRoles.includes(role)));
  } catch { return []; }
}

function Sources({ label, count, children }: { label: string; count: number; children: () => ReactNode }) {
  const [expanded, setExpanded] = useState(false);
  return <details onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>{label} ({count})</summary>{expanded && children()}
  </details>;
}

function Amounts({ values }: { values: Record<string, string> }) {
  return <>{Object.entries(values).map(([label, amount]) => <td className="amount" key={label}>{amount}</td>)}</>;
}

function Columns({ labels }: { labels: string[] }) {
  return <>{labels.map(label => <th className="amount" scope="col" key={label}>{label}</th>)}</>;
}

export function ManagementPanel({ dates }: { dates: ReturnType<typeof reportDates> }) {
  const session = useEntity();
  const storage = JSON.stringify(['management-v1', session.actor_id, session.organization_id, session.entity.id]);
  const [views, setViews] = useState(() => readViews(storage));
  const [name, setName] = useState('');
  const [message, setMessage] = useState('');
  const [open, setOpen] = useState(false);
  const [rules, setRules] = useState(empty);
  const [applied, setApplied] = useState(empty);
  const { start, end, compare_start, compare_end } = dates?.filters ?? {};
  const range = { start, end, compare_start, compare_end };
  const query = useQuery({
    enabled: open && !!dates, queryKey: [...resourceKey(session, 'reports'), 'management', range, applied],
    queryFn: ({ signal }) => api.management(session, range, applied, signal),
  });
  const report = query.data;
  const byCategory = report?.periods.map(period => {
    const grouped = new Map<string, Line[]>();
    for (const line of period.detail) {
      if (!line.category) continue;
      if (!grouped.has(line.key)) grouped.set(line.key, []);
      grouped.get(line.key)?.push(line);
    }
    return grouped;
  });
  const names = new Map(report?.targets.map(t => [t.id, t.name]));
  const categories = report?.targets.filter(t => t.id.startsWith('category:')) ?? [];
  function persist(next: View[], status: string) {
    try {
      localStorage.setItem(storage, JSON.stringify(next));
      setViews(next);
      setMessage(status);
    } catch { setMessage('Unable to save in this browser. Check site storage.'); }
  }
  function load(view?: View) {
    setName(view?.name ?? '');
    setRules(view?.rules ?? empty);
    setApplied(view?.rules ?? empty);
    setMessage('');
  }
  function mapping(id: string, category: boolean, label: string) {
    return <select aria-label={'Purpose for ' + label} value={rules.roles[id] ?? ''} onChange={e => {
      const roles = { ...rules.roles };
      if (e.target.value) roles[id] = e.target.value as Purpose;
      else delete roles[id];
      setRules({ ...rules, roles });
    }}>
      <option value="">Default</option>
      {(category ? categoryRoles : equityRoles).map(role => <option key={role}>{role}</option>)}
    </select>;
  }
  function sources(lines: Line[], label: string) {
    return <Sources label={label} count={lines.length}>{() =>
      <TableRegion label={label}><table><thead><tr><th>Source entry</th><th>Target</th><th>Purpose</th>
        <th className="amount">Signed amount</th><th>Line override</th></tr></thead>
        <tbody>{lines.map(line => <tr key={line.line}>
          <th scope="row">{line.date} · {line.kind} {line.source}<br />{line.reference} {line.description}</th>
          <td>{names.get(line.target)}{!line.selected && ' (excluded)'}</td>
          <td>{line.role} {line.warning || (line.unmapped && '· Unmapped')}</td>
          <td className="amount">{line.amount}</td>
          <td>{mapping(line.line, line.category, line.source + ' ' + names.get(line.target))}</td>
        </tr>)}</tbody></table></TableRegion>}</Sources>;
  }
  function capital(period: Period, offsets: boolean) {
    const rows = period.equity.filter(row => ['Offset', 'Closing'].includes(applied.roles['account:' + row.id]) === offsets);
    if (!rows.length) return null;
    const title = offsets ? 'Offset and closing accounts' : 'Capital accounts';
    return <TableRegion label={title}><table><caption>{title} · direct movements</caption>
      <thead><tr><th>Account</th><Columns labels={Object.keys(period.aggregate)} /></tr></thead>
      <tbody>{rows.map(row => <Fragment key={row.id}>
        <tr><th scope="row">{row.name}</th><Amounts values={row.values} /></tr>
        {row.subtotal && <tr><th scope="row">{row.name} including children</th><Amounts values={row.subtotal} /></tr>}
      </Fragment>)}</tbody>
    </table></TableRegion>;
  }
  return <details className="surface periodControls" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Detailed P&amp;L, capital and allocations</summary>
    <p>Management views use posted entries. Credits are positive and debits negative. The standard statements below stay unchanged.</p>
    <div className="actions">
      <label>Saved view <select value={views.some(v => v.name === name) ? name : ''} onChange={e => load(views.find(v => v.name === e.target.value))}>
        <option value="">New view</option>{views.map(v => <option key={v.name}>{v.name}</option>)}
      </select></label>
      <label>View name <input maxLength={80} value={name} onChange={e => { setName(e.target.value); setMessage(''); }} /></label>
      <ActionButton disabled={!name.trim()} onClick={() => {
        const title = name.trim();
        persist([...views.filter(v => v.name !== title), { name: title, rules }], 'Saved in this browser for this business and user.');
        setApplied(rules);
        setName(title);
      }}>{views.some(v => v.name === name.trim()) ? 'Update view' : 'Save view'}</ActionButton>
      <ActionButton disabled={!views.some(v => v.name === name)} onClick={() => persist(views.filter(v => v.name !== name), 'View removed.')}>Remove view</ActionButton>
      <ActionButton onClick={() => load()}>Reset rules</ActionButton>
    </div>
    {message && <p role="status">{message}</p>}
    {dates && open && (query.isPending ? <LoadingState label="Loading management reports." /> :
      query.isError ? <ErrorNotice operation="read" error={query.error} onReview={() => void query.refetch()} /> :
      report && <>
        <details><summary>Category filters and default purposes</summary>
          <p>Each choice includes descendants. Exclusions win. Leave Include empty for all categories. Use Ctrl or Command to select multiple.</p>
          <div className="formGrid">{(['include', 'exclude'] as const).map(field => <label key={field}>{field === 'include' ? 'Include' : 'Exclude'}
            <select multiple size={6} value={rules[field]} onChange={e => setRules({ ...rules, [field]: Array.from(e.target.selectedOptions, option => option.value) })}>
              {categories.map(t => <option key={t.id} value={t.id.slice(9)}>{t.name}</option>)}
            </select></label>)}</div>
          <p>Map clearing lines to Offset and only partner lines to allocations. Override individual lines under Sources. Unmapped journal categories count as realized and unmapped equity as other.</p>
          <div className="formGrid">{report.targets.map(t => <label key={t.id}>{t.id.startsWith('category:') ? 'Category' : 'Equity'} · {t.name}
            {mapping(t.id, t.id.startsWith('category:'), t.name)}</label>)}</div>
        </details>
        <div className="actions"><ActionButton tone="primary" onClick={() => setApplied(rules)}>Apply rules</ActionButton>
          {rules !== applied && <span role="status">Pending changes. Apply to refresh results.</span>}</div>
        {report.stale && <p role="alert">Some rules no longer match posted records. Review mappings or reset and rebuild the view.</p>}
        <p>Included: {applied.include.map(id => names.get('category:' + id) ?? 'Missing').join(', ') || 'All'} · Excluded: {applied.exclude.map(id => names.get('category:' + id) ?? 'Missing').join(', ') || 'None'}</p>
        <h3>Management P&amp;L and allocation reconciliation · {session.entity.currency_code}</h3>
        <p>Selected amounts follow category filters. Reconciliation covers the entire business. Opening + economic earnings − signed allocations = closing unallocated earnings.</p>
        <TableRegion label="Management comparison"><table><thead><tr><th>Measure</th><Columns labels={dates.profit} /></tr></thead>
          <tbody>{Object.keys(report.periods[0].totals).map(key => <tr key={key}><th scope="row">{key}</th>
            {report.periods.map((period, i) => <td className="amount" key={i}>{period.totals[key]}</td>)}</tr>)}</tbody></table></TableRegion>
        {report.periods.map((period, i) => <section key={i}>
          <h3>{dates.profit[i]}</h3>
          {period.totals.Difference !== '0.00' && <p role="alert">Reconciliation difference {period.totals.Difference}. Check clearing and partner lines.</p>}
          {!!period.issues.length && sources(period.issues, 'Review unmapped or unmatched lines through period end')}
          <TableRegion label="Category activity"><table><caption>Category P&amp;L · management columns use selected categories</caption>
            <thead><tr><th>Category</th><Columns labels={Object.keys(period.categories[0]?.subtotal ?? {})} /></tr></thead>
            <tbody>{period.categories.map(row => <Fragment key={row.id}><tr><th scope="row">{row.name}
              {sources(byCategory?.[i].get(row.id) ?? [], 'Direct sources')}</th><Amounts values={row.direct} /></tr>
              {Object.keys(row.direct).some(k => row.direct[k] !== row.subtotal[k]) &&
                <tr><th scope="row">{row.name} including children</th><Amounts values={row.subtotal} /></tr>}
            </Fragment>)}</tbody>
          </table></TableRegion>
          <h4>Changes in equity</h4>
          {capital(period, false)}{capital(period, true)}
          <TableRegion label="Equity totals"><table><thead><tr><th>Scope</th><Columns labels={Object.keys(period.aggregate)} /></tr></thead>
            <tbody><tr><th scope="row">All equity accounts</th><Amounts values={period.aggregate} /></tr></tbody></table></TableRegion>
          {sources(period.detail, 'Sources for all movements')}
        </section>)}
      </>)}
  </details>;
}
