import type { Result } from '../api/client'

function Grid({ labels, rows }: { labels: string[]; rows: Result['rows'] }) {
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            {labels.map((label, i) => (
              <th key={i}>{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((value, j) => (
                <td key={j}>{value ?? '—'}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Analysis({ result }: { result: Result }) {
  const a = result.analysis
  return (
    <>
      {result.corrections?.map((note, i) => (
        <small key={i}>{note}。</small>
      ))}
      {a && (
        <section className="analysis-steps">
          <h3>
            {a.mode === 'compare' ? '跨月对比' : '深度分析'} · {result.metrics[0].label}（
            {result.metrics[0].unit}）
          </h3>
          {a.rows && a.rows.length > 0 && (
            <Grid
              labels={[
                '分组',
                '基期 ' + a.steps[0].date_range.start.slice(0, 7),
                '本期 ' + result.date_range.start.slice(0, 7),
                '差额',
                '变化率',
              ]}
              rows={a.rows}
            />
          )}
          {a.notes.map((note, i) => (
            <p key={i}>{note}</p>
          ))}
          {a.steps.map((step, i) => (
            <details key={i}>
              <summary>
                {step.title} · {step.rows.length} 行 · {step.query.duration_ms} ms
              </summary>
              <Grid labels={step.columns.map((c) => c.label)} rows={step.rows} />
              <pre>{step.query.sql}</pre>
              <pre>{JSON.stringify(step.query.params, null, 2)}</pre>
            </details>
          ))}
          <small>追问、CSV 导出与空间分享沿用主查询。以上附加分析仅在本人结果中展示。</small>
        </section>
      )}
      {!!result.references?.length && (
        <details>
          <summary>业务文档参考 · v{result.semantic_version}</summary>
          {result.references.map((doc) => (
            <div key={doc.title}>
              <b>{doc.title}</b>
              <small>
                {' '}
                · 第 {doc.paragraph} 段 · {doc.reason} ·{' '}
                {result.metrics.find((m) => m.id === doc.metric)?.label}
              </small>
              <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{doc.body}</p>
            </div>
          ))}
        </details>
      )}
    </>
  )
}
