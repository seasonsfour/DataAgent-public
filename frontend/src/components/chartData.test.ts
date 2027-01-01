import { describe, expect, it } from 'vitest'
import type { Result } from '../api/client'
import { chartData } from './chartData'

const sample = {
  chart: { type: 'bar', x: 'channel', y: ['sales'] },
  columns: [
    { key: 'channel', type: 'string', label: '渠道' },
    { key: 'sales', type: 'decimal', unit: 'CNY', label: '销售额' },
  ],
  rows: [
    ['线上', '123.45'],
    ['门店', null],
    ['经销', '0.00'],
  ],
} as Result

describe('chartData', () => {
  it('keeps row order, gaps, zero and units', () => {
    expect(chartData(sample)).toEqual({
      type: 'bar',
      unit: 'CNY',
      labels: ['线上', '门店', '经销'],
      series: [{ name: '销售额', data: [123.45, null, 0] }],
    })
  })
  it.each(['90071992547409.92', '70100000000000.001', '', 'Infinity', '1,200.00', '<b>'])(
    'falls back to the table when the amount is unsafe (%s)',
    (value) => {
      expect(chartData({ ...sample, rows: [['门店', value]] })).toBeNull()
    },
  )
  it('rejects missing and repeated axes, malformed rows and incompatible units', () => {
    for (const chart of [
      { ...sample.chart, type: 'line' },
      { ...sample.chart, y: ['missing'] },
      { ...sample.chart, y: ['sales', 'sales'] },
      { ...sample.chart, x: 'sales' },
    ])
      expect(chartData({ ...sample, chart })).toBeNull()
    expect(chartData({ ...sample, rows: [['门店']] })).toBeNull()
    expect(
      chartData({
        ...sample,
        columns: [...sample.columns, { key: 'qty', type: 'integer', label: '销售件数', unit: '件' }],
        chart: { ...sample.chart, y: ['sales', 'qty'] },
        rows: [['线上', '10.00', 2]],
      }),
    ).toBeNull()
  })
})
