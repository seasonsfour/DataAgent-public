import type { Result } from '../api/client'
type Series = { name: string; data: (number | null)[] }
export function chartData(r: Pick<Result,'chart'|'rows'|'columns'>) {
  const { type, x, y } = r.chart
  if ((type !== 'bar' && type !== 'line') || !x || !y?.length || !r.rows.length) return null
  const xi = r.columns.findIndex((c) => c.key === x)
  if (xi < 0 || r.columns[xi].type !== 'string' || new Set(y).size !== y.length) return null
  if (r.columns.length !== y.length + 1 || r.rows.some((row) => row.length !== r.columns.length))
    return null
  if (
    type === 'line'
      ? !['day', 'week', 'month'].includes(x)
      : !['channel', 'category', 'region'].includes(x)
  )
    return null
  const series: Series[] = []
  let unit: string | undefined
  for (const key of y) {
    const index = r.columns.findIndex((c) => c.key === key)
    const c = r.columns[index]
    if (!c || !['decimal', 'integer'].includes(c.type) || !c.unit || (unit && unit !== c.unit))
      return null
    unit = c.unit
    const data: (number | null)[] = []
    for (const row of r.rows) {
      const v = row[index]
      if (v === null) {
        data.push(null)
        continue
      }
      if (typeof v === 'string' && !/^-?\d+(\.\d+)?$/.test(v)) return null
      const n = Number(v)
      if (
        !Number.isFinite(n) ||
        Math.abs(n) > Number.MAX_SAFE_INTEGER ||
        (c.type === 'integer' && !Number.isSafeInteger(n))
      )
        return null
      if (
        c.type === 'decimal' &&
        (!Number.isSafeInteger(Math.round(n * 100)) || n.toFixed(2) !== String(v))
      )
        return null
      data.push(n)
    }
    series.push({ name: c.label, data })
  }
  return { type, unit, labels: r.rows.map((row) => String(row[xi] ?? '—')), series }
}
