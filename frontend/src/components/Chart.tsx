import { useEffect, useRef, useState } from 'react'
import { init, use } from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { chartData } from './chartData'
use([BarChart, LineChart, PieChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])

export default function Chart({
  data,
  additive,
}: {
  additive: boolean
  data: NonNullable<ReturnType<typeof chartData>>
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [choice, setChoice] = useState('auto')
  const ring =
    additive &&
    data.type === 'bar' &&
    data.series.length === 1 &&
    data.series[0].data.length <= 10 &&
    data.series[0].data.every((x) => x !== null && x >= 0) &&
    data.series[0].data.some((x) => x !== null && x > 0)
  const mode = choice === 'auto' || (choice === 'ring' && !ring) ? data.type : choice
  useEffect(() => {
    const element = ref.current!,
      chart = init(element)
    chart.setOption(
      mode === 'ring'
        ? {
            animation: false,
            tooltip: { trigger: 'item', renderMode: 'richText', confine: true },
            legend: { top: 0, type: 'scroll' },
            series: [
              {
                type: 'pie',
                radius: ['38%', '66%'],
                center: ['50%', '56%'],
                label: { formatter: '{b}' },
                data: data.labels.map((name, i) => ({ name, value: data.series[0].data[i] })),
              },
            ],
          }
        : {
            animation: false,
            color: ['#0b9481', '#547dcc', '#df9944'],
            tooltip: { trigger: 'axis', renderMode: 'richText', confine: true },
            grid: { containLabel: true, left: 8, right: 12, bottom: 8, top: 46 },
            legend: { right: 0, textStyle: { color: '#566876' } },
            xAxis: {
              type: 'category',
              data: data.labels,
              axisTick: { show: false },
              axisLine: { lineStyle: { color: '#dce4e7' } },
              axisLabel: { color: '#607380', hideOverlap: true },
            },
            yAxis: {
              type: 'value',
              name: data.unit,
              nameGap: 14,
              splitLine: { lineStyle: { type: 'dashed', color: '#e0ebea' } },
            },
            series: data.series.map((s) => ({
              ...s,
              type: mode === 'area' ? 'line' : mode,
              areaStyle: mode === 'area' ? { opacity: 0.15 } : undefined,
              barMaxWidth: 58,
              itemStyle: mode === 'bar' ? { borderRadius: [5, 5, 0, 0] } : undefined,
              connectNulls: false,
            })),
          },
    )
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(element)
    return () => {
      observer.disconnect()
      chart.dispose()
    }
  }, [data, mode])
  return (
    <>
      <label className="chart-choice">
        图表类型
        <select value={choice} onChange={(e) => setChoice(e.target.value)}>
          <option value="auto">自动</option>
          <option value="bar">柱状图</option>
          {data.type === 'line' && <option value="area">面积图</option>}
          {ring && <option value="ring">环形图</option>}
        </select>
      </label>
      <div role="img" className="chart" aria-label="分析图表" ref={ref} />
    </>
  )
}
