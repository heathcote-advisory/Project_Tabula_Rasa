import type { Schemas } from '../../api/client';
import { ActionButton, TableRegion } from '../../components/VisualPrimitives';
import { downloadCsv } from '../../components/downloadCsv';
import type { ReportOptions } from './reportDates';

const basis = 'Ledger posting dates Â· Cash and accrual conversions unsupported';

function signed(value: string | null) {
  if (value == null) return 'N/A';
  return value.startsWith('-') || /^0\.00$/.test(value) ? value : '+' + value;
}

export function Statement({ title, lines, dates, options, currency }: {
  title: string; lines: Schemas['StatementLine'][]; dates: string[]; options: ReportOptions; currency: string;
}) {
  const compare = dates.length > 1;
  const amount = compare && options.amount;
  const percent = compare && options.percent;
  const headings = ['Line', ...dates.map((date, i) => (i ? 'Comparison · ' : 'Selected · ') + date), ...(amount ? [currency === 'USD' ? '$ change' : currency + ' change'] : []),
    ...(percent ? ['% change'] : [])];
  const rows = lines.map(line => ({
    ...line,
    values: [line.selected, ...(compare ? [line.comparison ?? 'â€”'] : []),
      ...(amount ? [signed(line.change)] : []),
      ...(percent ? [line.percent == null ? 'N/A' : signed(line.percent) + '%'] : [])],
  }));
  const groups = new Map<string, typeof rows>();
  for (const row of rows) {
    const group = groups.get(row.group);
    if (group) group.push(row);
    else groups.set(row.group, [row]);
  }
  const caption = title + ' Â· ' + currency + ' Â· ' + basis;
  function save() {
    downloadCsv([['Line type · ' + caption, 'Group', 'Depth', ...headings], ...rows.map(row =>
      [row.subtotal ? 'Total' : 'Direct', row.group, String(row.depth), row.label, ...row.values])],
    title.toLowerCase().replaceAll(' ', '-') + '-' + currency + '.csv', 4);
  }
  return <div className="statement">
    <div className="actions"><ActionButton onClick={save}>Download {title.toLowerCase()} CSV</ActionButton></div>
    <TableRegion label={title + ' detail'}><table><caption>{caption}</caption>
      <thead><tr>{headings.map((heading, index) => <th key={index} scope="col" className={index ? 'amount' : ''}>{heading}</th>)}</tr></thead>
      {Array.from(groups, ([name, entries]) => <tbody key={name}>
        {name && <tr><th scope="rowgroup" colSpan={headings.length} className="statementGroup">
          {name}{entries[0].depth === 0 && (title === 'Balance sheet' ? ' · No accounts in ' + name + '.' : ' · No activity.')}
        </th></tr>}
        {entries.map((row, index) => <tr key={index} className={row.subtotal ? 'statementTotal' : ''}>
          <th scope="row" className="tableText" style={{ paddingInlineStart: (1 + row.depth) + 'rem' }}>{row.label}</th>
          {row.values.map((value, i) => <td key={i} className="amount">{value}</td>)}
        </tr>)}
      </tbody>)}
    </table></TableRegion>
  </div>;
}
