import { expect, it } from 'vitest';
import { reportDates, type ReportOptions } from './reportDates';

const options: ReportOptions = { period: 'Quarter', mode: 'Previous quarter', anchor: '2026-02-01', amount: true, percent: true };

it('rolls Q1 into prior Q4 or the prior year and supports historical years', () => {
  expect(reportDates(options)?.filters).toMatchObject({ start: '2026-01-01', end: '2026-03-31',
    compare_start: '2025-10-01', compare_end: '2025-12-31' });
  expect(reportDates({ ...options, mode: 'Same quarter last year' })?.filters).toMatchObject({
    compare_start: '2025-01-01', compare_end: '2025-03-31' });
  expect(reportDates({ ...options, period: 'Year', mode: 'Previous year', anchor: '2025-05-07' })?.filters)
    .toMatchObject({ start: '2025-01-01', end: '2025-12-31', compare_start: '2024-01-01', compare_end: '2024-12-31' });
});

it('matches elapsed days across leap dates and caps shorter quarters', () => {
  const ytd = reportDates({ ...options, period: 'Year to date', mode: 'Previous year', anchor: '2024-02-29' });
  expect(ytd?.filters.compare_end).toBe('2023-03-01');
  expect(ytd?.profit.every(label => label.includes('partial'))).toBe(true);
  expect(reportDates({ ...options, period: 'Quarter to date', anchor: '2026-06-30' })?.filters.compare_end).toBe('2026-03-31');
});

it('keeps independent custom dates and rejects incomplete or reversed comparisons', () => {
  const custom = { ...options, mode: 'Custom' as const, priorStart: '2025-01-01', cutoff: '2025-08-31' };
  expect(reportDates(custom)).toBeUndefined();
  expect(reportDates({ ...custom, priorEnd: '2024-12-31' })).toBeUndefined();
  expect(reportDates({ ...custom, priorEnd: '2025-09-30' })?.filters).toMatchObject({
    compare_start: '2025-01-01', compare_end: '2025-09-30', compare_as_of: '2025-08-31' });
});

it('rejects invalid preset dates even when parsing rolls them into another month', () => {
  for (const anchor of ['2026-02-31', '2026-13-01', '2026-01-00', '2026-xx-02']) {
    expect(reportDates({ ...options, period: 'Quarter to date', anchor })).toBeUndefined();
  }
});
