import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api, ws, type Dataset } from '../api/client'
import { ErrorBox } from './Common'

const cycles = { daily: '日报', weekly: '周报', monthly: '月报' }
type Sub = {
  id: string
  name: string
  cadence: keyof typeof cycles
  dimension: string
  next_at: string
  enabled: boolean
}

export function Briefs({ wid, user, datasets }: { wid: string; user: string; datasets: Dataset[] }) {
  const path = ws(wid) + '/briefs',
    nav = useNavigate(),
    qc = useQueryClient()
  const [did, setDid] = useState(''),
    [cadence, setCadence] = useState('weekly'),
    [dimension, setDimension] = useState('channel')
  const [repeat, setRepeat] = useState(false),
    [hour, setHour] = useState(9)
  const current = datasets.find((x) => x.id === did) || datasets[0]
  const key = [user, wid, 'briefs']
  const items = useQuery({ queryKey: key, queryFn: () => api<Sub[]>(path), staleTime: 0 })
  const create = useMutation({
    mutationFn: () =>
      api<{ conversation_id: string }>(path, 'POST', {
        dataset_id: current.id,
        cadence,
        dimension,
        repeat,
        hour,
      }),
    onSuccess: async (row) => {
      await qc.invalidateQueries({ queryKey: [user, wid] })
      nav('/w/' + wid + '/chat/' + row.conversation_id)
    },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api(path + '/' + id, 'DELETE'),
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  })
  return (
    <details className="panel brief">
      <summary>
        销售与退款简报 · 立即生成或订阅 {items.data?.length ? '（已订阅 ' + items.data.length + '）' : ''}
      </summary>
      {current && (
        <>
          <p>
            按数据截至日 {current.date_max}{' '}
            生成当日、本周至今或本月至今的报告。系统分别统计销售与退款，核对分组后自动收藏。固定快照不会随时间更新。
          </p>
          <form
            className="report-tools"
            onSubmit={(e) => {
              e.preventDefault()
              create.mutate()
            }}
          >
            <select aria-label="简报数据集" value={current.id} onChange={(e) => setDid(e.target.value)}>
              {datasets.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </select>
            <select aria-label="简报周期" value={cadence} onChange={(e) => setCadence(e.target.value)}>
              {Object.entries(cycles).map(([v, label]) => (
                <option key={v} value={v}>
                  {label}
                </option>
              ))}
            </select>
            <select aria-label="简报分组" value={dimension} onChange={(e) => setDimension(e.target.value)}>
              <option value="channel">按渠道</option>
              <option value="region">按地区</option>
            </select>
            <label>
              <input type="checkbox" checked={repeat} onChange={(e) => setRepeat(e.target.checked)} />
              定时生成
            </label>
            {repeat && (
              <label>
                {cadence === 'monthly' ? '每月 1 日' : cadence === 'weekly' ? '每周一' : '每天'}（北京时间）
                <select
                  aria-label="定时生成时间"
                  value={hour}
                  onChange={(e) => setHour(Number(e.target.value))}
                >
                  {Array.from({ length: 24 }, (_, i) => (
                    <option key={i} value={i}>
                      {i}:00
                    </option>
                  ))}
                </select>
              </label>
            )}
            <button className="primary" disabled={create.isPending}>
              {repeat ? '订阅并立即生成' : '立即生成'}
            </button>
          </form>
        </>
      )}
      {items.data?.map((x) => (
        <div className="report-tools" key={x.id}>
          {x.name} · {x.dimension === 'region' ? '地区' : '渠道'}
          {cycles[x.cadence]} ·{' '}
          {x.enabled
            ? '下次生成 ' +
              new Date(x.next_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) +
              '（北京时间）'
            : '数据源停用'}
          <button className="outline" disabled={remove.isPending} onClick={() => remove.mutate(x.id)}>
            取消订阅
          </button>
        </div>
      ))}
      {[items.error, create.error, remove.error].map((e, i) => e && <ErrorBox key={i} error={e} />)}
    </details>
  )
}
