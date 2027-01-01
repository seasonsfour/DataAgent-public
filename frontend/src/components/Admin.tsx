import { useEffect, useState } from 'react'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, ChevronDown, Clock3, Coins, CheckCircle2, RefreshCw, ShieldCheck } from 'lucide-react'
import { api, ws, type Member, type AdminData, type AdminRun } from '../api/client'
import {
  Dialog,
  ErrorBox,
  Filter,
  Loading,
  Pager,
  Status,
  StatusFilter,
  localTime,
  stages,
  statuses,
} from './Common'
const pageSize = 15
const time = (n: number | null) => (n === null ? '—' : n.toLocaleString() + ' ms')
const usd = (n: number) => '$' + n.toFixed(6)
type Audit = {
  id: string
  created_at: string
  actor_id: string | null
  target_id: string | null
  trace_id: string | null
  action: string
  outcome: string
  code: string | null
}
const actions: Record<string, string> = {
  'conversation.create': '创建会话',
  'conversation.rename': '重命名会话',
  'conversation.delete': '删除会话',
  'run.submit': '提交任务',
  'run.cancel': '请求取消',
  'run.terminal': '任务结束',
  'run.retry': '任务重试',
  'run.delivery': '投递延迟',
  'report.export': '导出 CSV',
  'report.save': '收藏报告',
  'report.remove': '移除报告',
  'report.share': '分享报告',
  'report.revoke': '取消分享',
  'report.view': '查看分享',
  'report.compare': '报告对照',
  'brief.submit': '生成简报',
  'brief.subscribe': '订阅简报',
  'brief.unsubscribe': '取消订阅简报',
  'dictionary.publish': '发布词典',
  'dictionary.restore': '恢复词典',
  'source.approved': '批准数据源',
  'source.rejected': '停用数据源',
  change_role: '变更角色',
}
interface Props {
  wid: string
  user: string
}
export function Runs({ user, wid }: Props) {
  const [status, setStatus] = useState(''),
    [error, setError] = useState(''),
    [q, setQ] = useState(''),
    [page, setPage] = useState(0)
  const [live, setLive] = useState(true)
  const [alerts, setAlerts] = useState(true)
  const audit = useQuery({
    queryKey: [user, wid, 'admin', 'audit', alerts],
    queryFn: () => api<Audit[]>(ws(wid) + '/admin/audit?limit=20&alerts=' + alerts),
    refetchInterval: live ? 5000 : false,
  })
  const params = new URLSearchParams({
    status,
    error_code: error,
    run_id: q,
    limit: String(pageSize),
    offset: String(page * pageSize),
  })
  const query = useQuery({
    queryKey: [user, wid, 'admin', 'runs', params.toString()],
    queryFn: () => api<AdminData>(ws(wid) + '/admin/runs?' + params),
    placeholderData: keepPreviousData,
    staleTime: 0,
    refetchInterval: live ? 5000 : false,
  })
  const d = query.data,
    s = d?.stats
  useEffect(() => {
    if (d && !query.isPlaceholderData && page && !d.items.length) setPage(page - 1)
  }, [page, d, query.isPlaceholderData])
  function filter(s: string) {
    setStatus(s)
    setPage(0)
  }
  return (
    <section className="scroll">
      <div className="page admin">
        <div className="split heading">
          <h1>运行控制台</h1>
          <div className="actions">
            <label>
              <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} />每 5
              秒刷新
            </label>
            <button className="outline" onClick={() => {
              query.refetch()
              audit.refetch()
            }} disabled={query.isFetching}>
              <RefreshCw className={query.isFetching ? 'spin' : ''} />
              刷新
            </button>
          </div>
        </div>
        <p className="muted">当前工作空间的全部任务 · 仅展示运行元数据</p>
        {d && s && !query.error && (
          <>
            <div className="stats">
              <div className="panel">
                <span>
                  <Activity />
                  任务总数
                </span>
                <strong>{d.total.toLocaleString()}</strong>
                <small>
                  活动中{' '}
                  {(d.counts.QUEUED || 0) + (d.counts.RUNNING || 0) + (d.counts.CANCEL_REQUESTED || 0)}{' '}
                  个
                </small>
              </div>
              <div className="panel">
                <span>
                  <CheckCircle2 />
                  成功率
                </span>
                <strong>
                  {s.success_rate === null ? '—' : (s.success_rate * 100).toFixed(1) + '%'}
                </strong>
                <small>{d.counts.SUCCEEDED || 0} 个成功 / 全部终态任务</small>
              </div>
              <div className="panel">
                <span>
                  <Clock3 />
                  执行 P95
                </span>
                <strong>{time(s.p95_ms)}</strong>
                <small>
                  P50 {time(s.p50_ms)} · 排队 P95 {time(s.queue_p95_ms)}
                </small>
              </div>
              <div className="panel">
                <span>
                  <Coins />
                  预估费用 · USD
                </span>
                <strong>{usd(s.estimated_cost)}</strong>
                <small>
                  {s.model_calls} 次调用 · {s.tokens?.toLocaleString() ?? '未知'} Token
                </small>
              </div>
            </div>
            <div className="meta">
              耗时取最近 {s.sample_size} 个已开始并结束的任务。预估费用含未结算的预算预留。
            </div>
            <div className="distribution">
              {Object.entries(statuses).map(([key, label]) => (
                <button
                  key={key}
                  aria-pressed={key === status}
                  onClick={() => filter(status === key ? '' : key)}
                >
                  {label}
                  <b>{d.counts[key] || 0}</b>
                </button>
              ))}
            </div>
          </>
        )}
        <details className="panel audit">
          <summary>
            {alerts ? '异常告警' : '操作审计'} · 最近 20 条
            {audit.data && <b className={alerts && audit.data.length ? 'failure' : 'muted'}>　{audit.data.length} 条记录</b>}
          </summary>
          <label>
            <input type="checkbox" checked={alerts} onChange={e => setAlerts(e.target.checked)} />
            仅显示异常
          </label>
          {audit.error ? <ErrorBox error={audit.error} retry={() => audit.refetch()} /> :
            !audit.data ? <Loading /> : !audit.data.length ? <p>暂无记录</p> :
              audit.data.map(a => (
                <article key={a.id}>
                  <strong>{actions[a.action] || a.action} · {a.code || statuses[a.outcome.toUpperCase()] || a.outcome}</strong>
                  <time>{localTime(a.created_at)}</time>
                  <small>操作人 {a.actor_id || '—'}　对象 {a.target_id || '—'}</small>
                  <small>追踪 ID　{a.trace_id || '—'}</small>
                </article>
              ))}
        </details>
        <h2>任务记录</h2>
        <div className="toolbar">
          <Filter
            label="搜索任务 ID 前缀"
            max={36}
            change={(v) => {
              if (q !== v) {
                setQ(v)
                setPage(0)
              }
            }}
          />
          <StatusFilter value={status} onChange={filter} />
          <select
            aria-label="筛选错误类型"
            value={error}
            onChange={(e) => {
              setError(e.target.value)
              setPage(0)
            }}
          >
            <option value="">全部错误类型</option>
            {error && !d?.errors[error] && <option value={error}>{error}</option>}
            {Object.entries(d?.errors || {}).map(([code, n]) => (
              <option key={code} value={code}>
                {code} ({n})
              </option>
            ))}
          </select>
        </div>
        {query.error ? (
          <ErrorBox error={query.error} retry={() => query.refetch()} />
        ) : !d || query.isPlaceholderData ? (
          <Loading />
        ) : !d.items.length ? (
          <div className="empty">{d.total ? '没有符合条件的任务' : '还没有任务记录'}</div>
        ) : (
          <div className="panel runs">
            <div className="run-row headings">
              <span>任务 ID / 创建时间</span>
              <span>状态</span>
              <span>排队 / 执行</span>
              <span>模型</span>
              <span>Token</span>
              <span>预估费用</span>
            </div>
            {d.items.map((r) => (
              <RunDetail key={r.run_id} r={r} />
            ))}
          </div>
        )}
        {d && (
          <Pager
            page={page}
            more={(page + 1) * pageSize < d.matched}
            setPage={setPage}
            total={d.matched}
          />
        )}
      </div>
    </section>
  )
}
function RunDetail({ r }: { r: AdminRun }) {
  const max = Math.max(...r.spans.map((s) => s.elapsed_ms), 1)
  return (
    <details>
      <summary className="run-row">
        <div>
          <b>{r.run_id.slice(0, 8)}</b>
          <small>{localTime(r.created_at)}</small>
        </div>
        <div>
          <Status value={r.status} />
          {r.error_code && <small className="failure">{r.error_code}</small>}
        </div>
        <span>
          {time(r.queue_ms)} / {time(r.duration_ms)}
        </span>
        <span title={r.provider || ''}>{r.provider || '无外部调用'}</span>
        <span>{r.tokens ?? '未知'}</span>
        <span>{usd(r.estimated_cost)}</span>
        <ChevronDown />
      </summary>
      <section className="trace">
        <p>
          任务 ID　<code>{r.run_id}</code>
        </p>
        <p>追踪 ID　<code>{r.trace_id || r.run_id}</code></p>
        <p>
          排队 {time(r.queue_ms)} · 执行 {time(r.duration_ms)} · {r.tokens ?? '未知'} Token ·{' '}
          {usd(r.estimated_cost)}
        </p>
        <p>
          当前阶段　{stages[r.stage] || r.stage}　·　执行尝试 {r.attempt} 次　·　错误类型{' '}
          {r.error_code || '无'}
        </p>
        <h3>节点耗时</h3>
        {r.spans.length ? (
          r.spans.map((s, i) => (
            <div key={i} className="span">
              <span>
                {r.attempt > 1 ? '#' + s.attempt + ' ' : ''}
                {stages[s.node] || s.node}
              </span>
              <div>
                <i className={s.status} style={{ width: (s.elapsed_ms / max) * 100 + '%' }} />
              </div>
              <span>{time(s.elapsed_ms)}</span>
              <span>{s.status === 'ok' ? '正常' : s.status}</span>
            </div>
          ))
        ) : (
          <small>暂无节点记录</small>
        )}
        <h3>模型调用</h3>
        {r.calls.length ? (
          r.calls.map((c, i) => (
            <p key={i}>
              {c.model} · {c.status} · 输入 {c.input_tokens ?? '未知'} / 输出 {c.output_tokens ?? '未知'}{' '}
              Token · {usd(c.estimated_cost)}
            </p>
          ))
        ) : (
          <small>没有外部模型调用记录</small>
        )}
      </section>
    </details>
  )
}
const roleLabel = { admin: '管理员', analyst: '分析员' }
export function Members({ wid, user, refresh }: Props & { refresh: () => Promise<void> }) {
  const path = ws(wid) + '/admin/members',
    qc = useQueryClient()
  const data = useQuery({
    queryKey: [user, wid, 'admin', 'members'],
    queryFn: () => api<Member[]>(path),
    staleTime: 0,
  })
  const [target, setTarget] = useState<Member | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('')
  const admins = data.data?.filter((m) => m.role === 'admin').length || 0
  const next = target?.role === 'admin' ? 'analyst' : 'admin'
  async function confirm() {
    if (!target || busy) return
    setBusy(true)
    setError('')
    try {
      await api(path + '/' + target.user_id, 'PATCH', { role: next })
      if (target.user_id === user) {
        await refresh()
        qc.removeQueries({ queryKey: [user, wid, 'admin'] })
      } else await data.refetch()
      setTarget(null)
    } catch (e) {
      setError((e as Error).message)
      void data.refetch()
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="scroll">
      <div className="page">
        <h1>成员管理</h1>
        <p className="muted">管理当前工作空间的成员角色。至少保留一名管理员。</p>
        {data.error ? (
          <ErrorBox error={data.error} retry={() => data.refetch()} />
        ) : !data.data ? (
          <Loading />
        ) : (
          <div className="panel members">
            <div className="split">
              <h3>空间成员 · {data.data.length}</h3>
              <small>管理员 {admins} 人</small>
            </div>
            {data.data.map((m) => {
              const last = admins === 1 && m.role === 'admin'
              return (
                <div className="member" key={m.user_id}>
                  <span className="avatar">{m.email[0].toUpperCase()}</span>
                  <div>
                    <b>{m.email}</b>
                    {m.user_id === user && <small>当前账号</small>}
                  </div>
                  <span>
                    {m.role === 'admin' && <ShieldCheck />}
                    {roleLabel[m.role]}
                  </span>
                  <button
                    className="outline"
                    disabled={last}
                    onClick={() => {
                      setError('')
                      setTarget(m)
                    }}
                  >
                    {last ? '唯一管理员' : '更改角色'}
                  </button>
                </div>
              )
            })}
          </div>
        )}
        {target && (
          <Dialog
            title="更改成员角色"
            close={() => {
              if (!busy) setTarget(null)
            }}
          >
            <p>
              将 {target.email} 的角色从{roleLabel[target.role]}改为{roleLabel[next]}？
            </p>
            <p className="muted">
              {next === 'admin'
                ? '该成员将可以查看空间运行记录并管理成员角色。'
                : target.user_id === user
                  ? '你将失去控制台和成员管理权限。'
                  : '该成员将失去控制台和成员管理权限。'}
            </p>
            {error && <ErrorBox error={error} />}
            <div className="dialog-actions">
              <button className="outline" disabled={busy} onClick={() => setTarget(null)}>
                取消
              </button>
              <button className="primary" disabled={busy} onClick={confirm}>
                确认更改
              </button>
            </div>
          </Dialog>
        )}
      </div>
    </section>
  )
}
