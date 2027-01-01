import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BookOpenCheck, History } from 'lucide-react'
import { api, ws, type Semantic } from '../api/client'
import { Dialog, ErrorBox } from './Common'

type Props = { user: string; wid: string; data: Semantic }

export function DictionaryEditor({ user, wid, data }: Props) {
  const [open, setOpen] = useState(false)
  const [metric, setMetric] = useState(data.metrics[0])
  const [alias, setAlias] = useState('')
  const [note, setNote] = useState('')
  const [viewNote, setViewNote] = useState('')
  const [restore, setRestore] = useState('')
  const path = ws(wid) + '/admin/datasets/' + encodeURIComponent(data.id) + '/versions'
  const qc = useQueryClient()
  const versions = useQuery({
    queryKey: [user, wid, 'versions', data.id, data.semantic_version],
    queryFn: () => api<number[]>(path),
  })
  const publish = useMutation({
    mutationFn: () =>
      api(path, 'POST', {
        base_version: data.semantic_version,
        ...(restore
          ? { restore_version: Number(restore) }
          : {
              metric: metric.id,
              aliases: alias
                .split(/[,，、]/)
                .map((x) => x.trim())
                .filter(Boolean),
              note,
              view_note: viewNote,
            }),
      }),
    onSuccess: async () => {
      await Promise.all(
        ['semantic', 'datasets', 'versions'].map((k) => qc.invalidateQueries({ queryKey: [user, wid, k] })),
      )
      setOpen(false)
    },
  })
  function select(id: string) {
    const m = data.metrics.find((m) => m.id === id)!
    setMetric(m)
    setAlias((m.custom_aliases || []).join('，'))
    setNote(m.note || '')
    setViewNote(m.view_note || '')
  }
  return (
    <div className="report-tools">
      <button
        className="outline"
        onClick={() => {
          select(metric.id)
          setRestore('')
          setOpen(true)
        }}
      >
        <BookOpenCheck />
        编辑并发布词典
      </button>
      {versions.data && versions.data.length > 1 && (
        <label>
          <History />
          历史版本
          <select
            aria-label="历史版本"
            value=""
            onChange={(e) => {
              if (e.target.value) {
                setRestore(e.target.value)
                setOpen(true)
              }
            }}
          >
            <option value="">选择要恢复的版本</option>
            {versions.data.slice(1).map((v) => (
              <option value={v} key={v}>
                版本 v{v}
              </option>
            ))}
          </select>
        </label>
      )}
      {versions.error && <ErrorBox error={versions.error} />}
      {open && (
        <Dialog title={restore ? '恢复历史版本' : '编辑指标词典'} close={() => setOpen(false)}>
          <form
            className="dictionary-form"
            onSubmit={(e) => {
              e.preventDefault()
              publish.mutate()
            }}
          >
            {restore ? (
              <p>将 v{restore} 的全部词典内容发布为新版本，原有版本和历史结果会保留。</p>
            ) : (
              <>
                <label>
                  指标
                  <select value={metric.id} onChange={(e) => select(e.target.value)}>
                    {data.metrics.map((m) => (
                      <option value={m.id} key={m.id}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                </label>
                <p>
                  {metric.definition} · {metric.unit}
                </p>
                <label>
                  自定义别名
                  <input
                    placeholder="例如 营收总计，实收款项"
                    maxLength={150}
                    value={alias}
                    onChange={(e) => setAlias(e.target.value)}
                  />
                </label>
                <small>最多 8 个，用逗号分隔。内置别名和计算公式保持不变。</small>
                <label>
                  业务备注
                  <textarea
                    rows={3}
                    maxLength={300}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                </label>
                <label>
                  {metric.id === 'refund_amount' ? '退款记录' : '支付订单项'}视图说明
                  <textarea
                    rows={2}
                    maxLength={600}
                    value={viewNote}
                    onChange={(e) => setViewNote(e.target.value)}
                  />
                </label>
                <small>
                  视图说明供同一视图的所有指标共用。发布后开启新版本，旧版对话条件不会自动继承。
                </small>
              </>
            )}
            {publish.error && <ErrorBox error={publish.error} />}
            <div className="dialog-actions">
              <button className="primary" disabled={publish.isPending}>
                发布 v{data.semantic_version + 1}
              </button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  )
}
