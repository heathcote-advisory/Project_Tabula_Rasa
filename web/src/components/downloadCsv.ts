import { downloadBlob } from './downloadBlob';

// CSV quoting alone does not prevent spreadsheet formula evaluation.
export function csvCell(value: string) {
  const text = /^[\s\uFEFF]*[=+@-]/.test(value) || /^[\t\r\n]/.test(value) ? "'" + value : value;
  return '"' + text.replaceAll('"', '""') + '"';
}

export function downloadCsv(rows: string[][], filename: string, numericFrom = Infinity) {
  const text = rows.map(row => row.map((value, index) =>
    index >= numericFrom && /^[+-]?\d+\.\d{2}%?$/.test(value) ? '"' + value + '"' : csvCell(value)).join(',')).join('\r\n');
  downloadBlob(new Blob([text], { type: 'text/csv;charset=utf-8' }), filename);
}
