export type Period = 'Custom' | 'Quarter' | 'Year' | 'Quarter to date' | 'Year to date';
export type Comparison = 'None' | 'Previous quarter' | 'Same quarter last year' | 'Previous year' | 'Custom';
export type ReportOptions = {
  period: Period; mode: Comparison; anchor: string; start?: string; end?: string;
  priorStart?: string; priorEnd?: string; cutoff?: string; amount: boolean; percent: boolean;
};

function calendar(anchor: string, period: Period, offset = 0) {
  const [year, month] = anchor.split('-').map(Number);
  const quarter = period.startsWith('Quarter');
  const first = (quarter ? Math.floor((month - 1) / 3) * 3 : 0) + offset;
  const start = Date.UTC(year, first, 1);
  const last = Date.UTC(year, first + (quarter ? 3 : 12), 0);
  const elapsed = Date.parse(anchor) - Date.UTC(year, first - offset, 1);
  const end = period.endsWith('to date') ? Math.min(last, start + elapsed) : last;
  return { start: new Date(start).toISOString().slice(0, 10), end: new Date(end).toISOString().slice(0, 10) };
}

export function reportDates(o: ReportOptions) {
  const preset = o.period !== 'Custom';
  if (preset) {
    // Date controls can fall back to text, and some engines normalize impossible dates.
    if (o.anchor < '1001-01-01' || o.anchor.length !== 10) return;
    const time = Date.parse(o.anchor);
    if (!Number.isFinite(time) || new Date(time).toISOString().slice(0, 10) !== o.anchor) return;
  }
  const selected = preset ? calendar(o.anchor, o.period) : { start: o.start, end: o.end };
  if (selected.start && selected.end && selected.start > selected.end) return;
  const partial = o.period.endsWith('to date') ? ' · partial' : '';
  const prior = o.mode === 'None' ? undefined : o.mode === 'Custom'
    ? { start: o.priorStart, end: o.priorEnd }
    : calendar(o.anchor, o.period, o.mode === 'Previous quarter' ? -3 : -12);
  if (prior && (!prior.end || (prior.start && prior.start > prior.end))) return;
  const cutoff = o.mode === 'Custom' ? o.cutoff : undefined;
  const range = ({ start, end }: typeof selected) => (start || 'All prior dates') + ' through ' + (end || 'latest date');
  const comparison = o.mode + (o.mode === 'Custom' ? '' : partial);
  return {
    filters: { ...selected, compare_start: prior?.start, compare_end: prior?.end, compare_as_of: cutoff },
    profit: [o.period + partial + ' · ' + range(selected), ...(prior ? [comparison + ' · ' + range(prior)] : [])],
    balance: [o.period + partial + ' · As of ' + (selected.end || 'latest date'),
      ...(prior ? [comparison + ' · As of ' + (cutoff || prior.end)] : [])],
  };
}
