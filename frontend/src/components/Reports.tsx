import { Briefs } from './Briefs'
import type { Dataset } from '../api/client'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bookmark, Download, Link2, Trash2 } from 'lucide-react'
import { api, ws, type Result, type SharedResult } from '../api/client'
import { Dialog, Loading, ErrorBox, localTime, Pager } from './Common'
import { ResultCard } from './ResultCard'

type Props = { wid: string; user: string }
type Report = {
  run_id: string
  title: string
  conversation_id: string
  created_at: string
  share_id: string | null
}
const root = (wid: string) => '/w/' + encodeURIComponent(wid)
const csv = (wid: string, id: string) =>
  '/api/v1' + ws(wid) + '/runs/' + encodeURIComponent(id) + '/result.csv'

export function ResultActions({ wid, user, result: r }: Props & { result: Result }) {
  const [open, setOpen] = useState(false)
  const [title, setTitle] = useState(r.date_range.start + ' · ' + r.metrics.map((m) => m.label).join('、'))
  const qc = useQueryClient()
  const save = useMutation({
    mutationFn: () => api(ws(wid) + '/reports/' + r.run_id, 'PUT', { title }),
    onSuccess: () => {
      setOpen(false)
      void qc.invalidateQueries({ queryKey: [user, wid, 'reports'] })
    },
  })
  return (
    <div className="report-tools">
      <a className="outline" href={csv(wid, r.run_id)} download>
        <Download />
        导出{r.truncated ? '可见行 ' : ' '}CSV
      </a>
      {save.isSuccess ? (
        <Link className="outline" to={root(wid) + '/reports'}>
          <Bookmark />
          查看我的报告
        </Link>
      ) : (
        <button className="outline" onClick={() => setOpen(true)}>
          <Bookmark />
          收藏报告
        </button>
      )}
      {open && (
        <Dialog title="收藏报告" close={() => setOpen(false)}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              save.mutate()
            }}
          >
            <label>
              报告名称
              <input autoFocus value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)} />
            </label>
            <p>仅自己可见。再次收藏同一结果会更新名称。删除原会话也会移除报告。</p>
            {save.error && <ErrorBox error={save.error} />}
            <div className="dialog-actions">
              <button className="primary" disabled={!title.trim() || save.isPending}>
                保存到我的报告
              </button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  )
}

function Shared({ wid, share }: { wid: string; share: string }) {
  const row = useQuery({
    queryKey: ['shared', wid, share],
    queryFn: () =>
      api<{ title: string; result: SharedResult }>(ws(wid) + '/shared/' + encodeURIComponent(share)),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: 15000,
  })
  if (row.error) return <ErrorBox error={row.error} />
  if (!row.data) return <Loading />
  return (
    <>
      <h1>{row.data.title}</h1>
      <p className="muted">空间内只读分享 · 保存时的数据快照</p>
      <ResultCard result={row.data.result} />
    </>
  )
}

function ReportItem({
  item,
  wid,
  user,
  picked,
  toggle,
}: { item: Report; picked: Report[]; toggle: (row: Report) => void } & Props) {
  const id = item.run_id
  const selected = picked.some((row) => row.run_id === id)
  const path = ws(wid) + '/reports/' + id
  const [open, setOpen] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [copied, setCopied] = useState('')
  const qc = useQueryClient()
  const query = useQuery({
    queryKey: [user, wid, 'result', item.conversation_id, id],
    enabled: open,
    queryFn: () => api<Result>(ws(wid) + '/runs/' + id + '/result'),
  })
  const action = useMutation({
    mutationFn: (mode: 'remove' | 'enable' | 'revoke') =>
      mode === 'remove' ? api(path, 'DELETE') : api(path + '/share', 'PUT', { enabled: mode === 'enable' }),
    onSuccess: async (_, mode) => {
      if (mode === 'remove' && selected) toggle(item)
      setConfirm(false)
      setCopied('')
      await qc.invalidateQueries({ queryKey: [user, wid, 'reports'] })
    },
  })
  const url = location.origin + root(wid) + '/reports?share=' + item.share_id
  return (
    <article className="panel saved-report">
      <div className="split">
        <div>
          <h3>{item.title}</h3>
          <small>
            {localTime(item.created_at, true)} · {item.share_id ? '空间内只读分享' : '仅自己可见'}
          </small>
        </div>
        <button className="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? '收起结果' : '查看结果'}
        </button>
      </div>
      <div className="report-tools">
        <label>
          <input
            type="checkbox"
            aria-label={'对照 ' + item.title}
            checked={selected}
            disabled={!selected && picked.length === 2}
            onChange={() => toggle(item)}
          />
          对照
        </label>
        <Link to={root(wid) + '/chat/' + item.conversation_id}>继续分析</Link>
        <a href={csv(wid, id)} download>
          <Download />
          导出 CSV
        </a>
        {item.share_id ? (
          <>
            <button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(url)
                  setCopied('链接已复制')
                } catch {
                  setCopied('请手动复制下方链接')
                }
              }}
            >
              <Link2 />
              复制链接
            </button>
            <button disabled={action.isPending} onClick={() => action.mutate('revoke')}>
              取消分享
            </button>
          </>
        ) : (
          <button disabled={action.isPending} onClick={() => action.mutate('enable')}>
            <Link2 />
            开启空间内分享
          </button>
        )}
        <button aria-label="移除收藏" onClick={() => setConfirm(true)}>
          <Trash2 />
          移除
        </button>
      </div>
      {item.share_id && (
        <div className="share-address">
          <small role="status">{copied || '仅本空间登录成员可打开'}</small>
          <input aria-label="只读分享链接" value={url} readOnly onFocus={(e) => e.target.select()} />
        </div>
      )}
      {action.error && <ErrorBox error={action.error} />}
      {open &&
        (query.error ? (
          <ErrorBox error={query.error} />
        ) : query.data ? (
          <ResultCard result={query.data} />
        ) : (
          <Loading />
        ))}
      {confirm && (
        <Dialog title="移除报告" close={() => setConfirm(false)}>
          <p>分享链接会立即失效，原会话和查询结果仍会保留。</p>
          <div className="dialog-actions">
            <button className="primary" disabled={action.isPending} onClick={() => action.mutate('remove')}>
              确认移除
            </button>
          </div>
        </Dialog>
      )}
    </article>
  )
}

type Comparison = Pick<Result, 'date_range' | 'rows' | 'snapshot_id' | 'semantic_version'> & {
  dimensions: string[]
}

function Compare({ wid, user, picked, clear }: Props & { picked: Report[]; clear: () => void }) {
  const ids = picked.map((r) => r.run_id)
  const result = useQuery({
    queryKey: [user, wid, 'reports', 'compare', ...ids],
    queryFn: () => api<Comparison>(ws(wid) + '/reports/' + ids[0] + '/compare/' + ids[1]),
    enabled: ids.length === 2,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
  if (!picked.length) return null
  const data = result.data
  return (
    <section className="panel saved-report" aria-label="销售与退款对照">
      <div className="split">
        <h3>销售与退款对照</h3>
        <button className="outline" onClick={clear}>
          清空选择
        </button>
      </div>
      <p>{picked.map((r) => r.title).join('　/　')}</p>
      {picked.length === 1 ? (
        <p>再勾选一份日期、分组和筛选条件相同的报告。两份报告应分别查询销售额和完成退款额。</p>
      ) : result.error ? (
        <ErrorBox error={result.error} />
      ) : !data ? (
        <Loading />
      ) : (
        <>
          <small>
            {data.date_range.start} 至 {data.date_range.end_exclusive}（不含结束日） · {data.snapshot_id} ·
            v{data.semantic_version}
          </small>
          <p>
            销售额按支付日统计，退款额按退款完成日统计。两列可能涉及不同批次的订单，不能直接相减或计算退款率。
          </p>
          {!data.rows.length ? (
            <div>两份报告均无记录。</div>
          ) : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    {data.dimensions.map((d) => (
                      <th key={d}>{d}</th>
                    ))}
                    <th>已支付销售额（元）</th>
                    <th>完成退款额（元）</th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row, i) => (
                    <tr key={i}>
                      {row.map((v, j) => (
                        <td key={j}>{v ?? '无记录'}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  )
}

export function Reports({
  wid,
  user,
  share,
  datasets,
}: Props & { datasets: Dataset[]; share: string | null }) {
  const [page, setPage] = useState(0)
  const [picked, setPicked] = useState<Report[]>([])
  function toggle(row: Report) {
    setPicked((prev) =>
      prev.some((r) => r.run_id === row.run_id)
        ? prev.filter((r) => r.run_id !== row.run_id)
        : [...prev, row].slice(0, 2),
    )
  }
  const query = useQuery({
    queryKey: [user, wid, 'reports', page],
    enabled: !share,
    staleTime: 0,
    queryFn: () => api<Report[]>(ws(wid) + '/reports?limit=11&offset=' + page * 10),
  })
  return (
    <section className="scroll">
      <div className="page">
        {share ? (
          <Shared wid={wid} share={share} />
        ) : (
          <>
            <h1>我的报告</h1>
            <p className="muted">收藏的分析结果保留原始日期和口径。分享仅限当前工作空间。</p>
            <Briefs wid={wid} user={user} datasets={datasets} />
            <Compare wid={wid} user={user} picked={picked} clear={() => setPicked([])} />
            {query.error ? (
              <ErrorBox error={query.error} />
            ) : !query.data ? (
              <Loading />
            ) : query.data.length ? (
              query.data
                .slice(0, 10)
                .map((item) => (
                  <ReportItem
                    key={item.run_id}
                    item={item}
                    wid={wid}
                    user={user}
                    picked={picked}
                    toggle={toggle}
                  />
                ))
            ) : (
              <div className="empty">
                {page ? '此页已无报告' : '在分析结果下方点击「收藏报告」即可保存。'}
              </div>
            )}
            <Pager page={page} more={(query.data?.length || 0) > 10} setPage={setPage} />
          </>
        )}
      </div>
    </section>
  )
}
