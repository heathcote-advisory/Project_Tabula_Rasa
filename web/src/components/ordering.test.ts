import { expect, it } from 'vitest';
import { compareDecimal, compareRank, compareText, hierarchy, pathChoices } from './ordering';

it('keeps nested children with their parents and retains unknown kinds, orphans and cycles', () => {
  const rows = [
    { id: 'c', name: 'A child', parent_id: 'p', kind: 'Income' },
    { id: 'expense', name: 'A expense', kind: 'Expense' },
    { id: 'p', name: 'Z income', kind: 'Income' },
    { id: 'grand', name: 'Grandchild', parent_id: 'c', kind: 'Income' },
    { id: 'other', name: 'Other', kind: 'Other' },
    { id: 'orphan', name: 'Orphan', parent_id: 'missing', kind: 'Other' },
    { id: 'cycle', name: 'Cycle', parent_id: 'cycle', kind: 'Other' },
  ];
  const order = hierarchy(rows, (a, b) => compareRank(a.kind, b.kind, ['Income', 'Expense']) || compareText(a.name, b.name));
  expect(order.map(item => item.row.id)).toEqual(['p', 'c', 'grand', 'expense', 'orphan', 'other', 'cycle']);
  expect(order.slice(0, 3).map(item => item.depth)).toEqual([0, 1, 2]);
  expect(order[2].parent).toBe('A child');
});
it('compares decimal fields exactly, including signs, different scales and large amounts', () => {
  expect(compareDecimal('9007199254740992.01', '9007199254740992.02')).toBe(-1);
  expect(compareDecimal('-10.00', '-2')).toBe(-1);
  expect(compareDecimal('2.0', '2.00')).toBe(0);
  expect(compareDecimal('10.01', '2.00')).toBe(1);
});

it('distinguishes identical nested choices without changing stored names or IDs', () => {
  const rows = ['Equipment', 'Vehicles'].flatMap(id => [
    { id, name: id }, { id: id + '1', name: 'Cost', parent_id: id },
    { id: id + '2', name: 'Depreciation', parent_id: id + '1' },
  ]);
  expect(pathChoices(rows).filter(row => row.id.endsWith('2')).map(row => [row.id, row.name])).toEqual([
    ['Equipment2', 'Equipment › Cost › Depreciation'], ['Vehicles2', 'Vehicles › Cost › Depreciation'],
  ]);
  expect(rows[2].name).toBe('Depreciation');
});
