import { expect, it } from 'vitest';
import { journalTotals } from './journalDraft';

it('distinguishes explicit same-side zero postings from incomplete amounts', () => {
  const line = { id: 'a', target_type: 'account', target_id: 'cash', amount: '0.00', side: 'Debit',
    description: 'Link', payee_id: '', new_payee_name: '' };
  const second = { ...line, id: 'b', target_id: 'bank' };
  expect(journalTotals([line, second])).toMatchObject({ balanced: true, debit: '0.00', credit: '0.00' });
  for (const amount of ['', '-1', '0.01']) {
    expect(journalTotals([line, { ...second, amount }]).balanced).toBe(false);
  }
});
