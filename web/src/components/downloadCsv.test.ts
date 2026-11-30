import { expect, it } from 'vitest';
import { csvCell } from './downloadCsv';

it('exports formula-leading user text as literal spreadsheet cells', () => {
  for (const value of ['=HYPERLINK("https://example.test")', '+SUM(A1:A2)', '-1+2', '@SUM(A1)', '  =1+1', '\t=1+1', '\r=1+1', '\ntext']) {
    expect(csvCell(value).startsWith('"\'')).toBe(true);
  }
  expect(csvCell('Office, "north"')).toBe('"Office, ""north"""');
  expect(csvCell('12.4')).toBe('"12.4"');
  expect(csvCell('2026-10-08')).toBe('"2026-10-08"');
});
