export function mileageTotal(rows: { miles: string }[]) {
  const tenths = rows.reduce((sum, row) => sum + Math.round(Number(row.miles) * 10), 0);
  return (tenths / 10).toFixed(1);
}
