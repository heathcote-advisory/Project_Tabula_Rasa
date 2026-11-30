import { sharedValue } from './sharedValue';
import { useId } from 'react';
import { Field } from '../../components/States';
import { ActionButton } from '../../components/VisualPrimitives';
import { activeChoices } from '../concurrency/useReferenceChoices';

const mixed = 'Mixed / Multiple values';
type Choice = { id: string; name: string };
type Reference = Choice & { active: boolean };
type FieldProps<T> = { label: string; current: T | undefined; value: T | undefined; set: (value: T | undefined) => void; applyLabel?: string };

function ApplyField<T>({ label, current, value, set, applyLabel }: FieldProps<T>) {
  return <label><input type="checkbox" checked={value !== undefined} disabled={current === undefined && value === undefined}
    onChange={event => set(event.target.checked ? current : undefined)} /> {applyLabel ?? `Apply ${label} to all selected`}</label>;
}

export function BulkSelectField({ options, emptyLabel, ...field }: FieldProps<string> & { options: Choice[]; emptyLabel?: string }) {
  const id = useId();
  const selected = field.value ?? field.current;
  let mixedValue = 'mixed:';
  while (options.some(option => option.id === mixedValue)) mixedValue += ':';
  return <Field id={id} label={field.label}>
    <ApplyField {...field} />
    <select id={id} value={selected ?? mixedValue} onChange={event => field.set(event.target.value)}>
      {selected === undefined && <option value={mixedValue} disabled>{mixed}</option>}
      {emptyLabel !== undefined && <option value="">{emptyLabel}</option>}
      {options.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
    </select>
  </Field>;
}

export function BulkTextField(field: FieldProps<string>) {
  const id = useId();
  return <Field id={id} label={field.label}>
    <ApplyField {...field} />
    <input id={id} value={field.value ?? field.current ?? ''} placeholder={field.current === undefined ? mixed : undefined}
      onChange={event => field.set(event.target.value)} />
  </Field>;
}

export function BulkTagsField({ rows, options, value, set }: {
  rows: { tag_ids?: string[] }[]; options: Reference[]; value: string[] | undefined; set: (value: string[] | undefined) => void;
}) {
  const id = useId();
  const current = sharedValue(rows.map(row => [...(row.tag_ids ?? [])].sort()), (a, b) => a.length === b.length && a.every((id, i) => id === b[i]));
  const retained = options.filter(tag => rows.length && rows.every(row => row.tag_ids?.includes(tag.id))).map(tag => tag.id);
  return <Field id={id} label="Tags">
    <ApplyField label="Tags" current={current} value={value} set={set} />
    {current === undefined && value === undefined && <p>{mixed}</p>}
    <select id={id} multiple value={value ?? current ?? []}
      onChange={event => set(Array.from(event.target.selectedOptions, option => option.value))}>
      {activeChoices(options, retained).map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
    </select>
    <ActionButton onClick={() => set([])}>Clear all Tags</ActionButton>
  </Field>;
}

export function BulkExpenseReferences({ rows, categories, payees, categoryKind, changes, set, payeeLabel = 'Payee / customer' }: {
  rows: { category_id: string; payee_id: string }[]; categories: (Choice & { kind: string })[]; payees: Reference[];
  categoryKind?: string; changes: { category_id?: string | null; payee_id?: string | null };
  set: (field: 'category_id' | 'payee_id', value: string | undefined) => void; payeeLabel?: string;
}) {
  const currentPayee = sharedValue(rows.map(row => row.payee_id));
  return <>
    {categoryKind ? <BulkSelectField label="Category" current={sharedValue(rows.map(row => row.category_id))}
      value={changes.category_id ?? undefined} set={value => set('category_id', value)}
      options={categories.filter(row => row.kind === categoryKind)} />
      : <p>Category changes require only Income or only Expense transactions.</p>}
    <BulkSelectField label={payeeLabel} applyLabel="Apply Payee to all selected" current={currentPayee}
      value={changes.payee_id ?? undefined} set={value => set('payee_id', value)}
      emptyLabel="None" options={activeChoices(payees, [currentPayee])} />
  </>;
}
