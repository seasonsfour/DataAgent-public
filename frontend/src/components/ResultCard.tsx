import { Component, lazy, Suspense, useMemo, type ReactNode } from 'react'
import { CircleCheck, CodeXml } from 'lucide-react'
import type { Result, SharedResult } from '../api/client'
import { chartData } from './chartData'
import { Loading } from './Common'
import { Analysis } from './Analysis'
const Chart = lazy(() => import('./Chart'))
// A missing chart bundle must not hide the table or the evidence for a result.
class ChartBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? (
      <p className="warning">图表暂时无法加载，请查看下方数据表。</p>
    ) : (
      this.props.children
    )
  }
}
export function ResultCard({
  result: r,
  children,
}: {
  result: Result | SharedResult
  children?: ReactNode
}) {
  const chart = useMemo(() => chartData(r), [r])
  return (
    <article className="panel result">
      <div className="split">
        <h3>
          <CircleCheck />
          分析结果
        </h3>
        <small>
          {r.row_count} 行 {'query' in r && ' · SQL ' + r.query.duration_ms + ' ms'}
        </small>
      </div>
      <p className="muted">
        {r.scope ?? r.date_range.start + ' 至 ' + r.date_range.end_exclusive + '（不含结束日）'}
      </p>
      {r.truncated && <p className="warning">结果已截断，仅显示前 {r.row_count} 行。</p>}
      <p className="finding">{r.summary}</p>
      {!r.rows.length ? (
        <div className="empty">当前条件下没有数据，请调整日期或筛选条件。</div>
      ) : r.chart.type === 'metric' ? (
        <div className="metrics">
          {r.columns.map((c, i) => (
            <div key={c.key}>
              <small>{c.label}</small>
              <strong>{r.rows[0][i] ?? '—'}</strong> {c.unit}
            </div>
          ))}
        </div>
      ) : (
        <>
          {chart && (
            <ChartBoundary>
              <Suspense fallback={<Loading label="正在绘制图表…" />}>
                <Chart
                  key={r.chart.x}
                  data={chart}
                  additive={
                    !r.truncated &&
                    r.metrics.length === 1 &&
                    r.metrics[0].id !== 'aov' &&
                    !(r.metrics[0].id === 'paid_orders' && r.chart.x === 'category')
                  }
                />
              </Suspense>
            </ChartBoundary>
          )}
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {r.columns.map((c) => (
                    <th key={c.key}>
                      {c.label}
                      {c.unit ? ' · ' + c.unit : ''}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {r.rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((v, j) => (
                      <td key={j}>{v ?? '—'}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {'query' in r && <Analysis result={r} />}
      <details>
        <summary>
          <CodeXml />
          {'query' in r ? '查询证据与指标口径' : '指标口径'}
        </summary>
        <p>
          快照 {r.snapshot_id} · 语义版本 v{r.semantic_version}
        </p>
        {r.metrics.map((m) => (
          <p key={m.id}>
            <b>{m.label}</b>　{m.definition}
            {m.note && <small>　业务备注　{m.note}</small>}
          </p>
        ))}
        {'query' in r && (
          <>
            <pre>{r.query.sql}</pre>
            <pre>{JSON.stringify(r.query.params, null, 2)}</pre>
            <small>任务 ID　{r.run_id}</small>
          </>
        )}
      </details>
      {children}
    </article>
  )
}
