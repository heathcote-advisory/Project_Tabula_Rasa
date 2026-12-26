import { localDate } from '../../components/localDate';
import { DateRangeFields } from '../../components/DateRangeFields';
import { Field } from '../../components/States';
import { ActionButton } from '../../components/VisualPrimitives';
import type { Comparison, Period, ReportOptions } from './reportDates';

export function ReportControls({ options: o, update, dashboard, currency }: {
  options: ReportOptions; update: (value: ReportOptions) => void; dashboard: boolean; currency: string;
}) {
  const change = (patch: Partial<ReportOptions>) => update({ ...o, ...patch });
  const quarter = o.period.startsWith('Quarter');
  return <>
    {!dashboard && <div className="formGrid">
      <Field id="period" label="Period"><select id="period" value={o.period} onChange={e =>
        change({ period: e.target.value as Period, mode: 'None', anchor: (o.period === 'Custom' && o.end) || o.anchor || localDate() })}>
        {['Custom', 'Quarter', 'Year', 'Quarter to date', 'Year to date'].map(name => <option key={name}>{name}</option>)}
      </select></Field>
      <Field id="comparison" label="Compare with"><select id="comparison" value={o.mode}
        onChange={e => change({ mode: e.target.value as Comparison })}>
        <option>None</option>
        {quarter && <><option>Previous quarter</option><option>Same quarter last year</option></>}
        {o.period.startsWith('Year') && <option>Previous year</option>}
        <option>Custom</option>
      </select></Field>
    </div>}
    <div className="formGrid">{o.period === 'Custom'
      ? <DateRangeFields prefix="report" start={o.start} end={o.end} endLabel="To / balance sheet as of"
          onStart={value => change({ start: value || undefined })} onEnd={value => change({ end: value || undefined })} />
      : <Field id="anchor" label={o.period.endsWith('to date') ? 'Through date (partial period)' : 'Any date in the selected ' + o.period.toLowerCase()}>
        <input id="anchor" type="date" min="1001-01-01" max="9999-12-31" value={o.anchor} onChange={e => change({ anchor: e.target.value })} /></Field>}
    </div>
    {o.mode === 'Custom' && <div className="formGrid">
      <Field id="prior-start" label="Comparison from (optional)"><input id="prior-start" type="date" value={o.priorStart ?? ''}
        onChange={e => change({ priorStart: e.target.value || undefined })} /></Field>
      <Field id="prior-end" label="Comparison to"><input id="prior-end" type="date" value={o.priorEnd ?? ''}
        onChange={e => change({ priorEnd: e.target.value })} /></Field>
      <Field id="cutoff" label="Comparison balance sheet as of (defaults to comparison end)"><input id="cutoff" type="date" value={o.cutoff ?? ''}
        onChange={e => change({ cutoff: e.target.value || undefined })} /></Field>
    </div>}
    <div className="actions">
      {o.mode !== 'None' && <>
        <label><input type="checkbox" checked={o.amount} onChange={e => change({ amount: e.target.checked })} /> {currency === 'USD' ? '$' : currency} change</label>
        <label><input type="checkbox" checked={o.percent} onChange={e => change({ percent: e.target.checked })} /> % change</label>
      </>}
      <ActionButton onClick={() => update({ period: 'Custom', mode: 'None', anchor: '', amount: true, percent: true })}>Clear dates</ActionButton>
    </div>
    {o.mode !== 'None' && <p>Change is selected minus comparison. Percent change uses the absolute comparison amount. A zero base shows N/A.</p>}
  </>;
}
