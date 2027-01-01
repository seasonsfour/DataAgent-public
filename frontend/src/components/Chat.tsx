import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUp,
  ArrowUpRight,
  ChartNoAxesColumn,
  ChartSpline,
  CalendarDays,
  MapPin,
  RefreshCcw,
  LoaderCircle,
  Square,
  Database,
} from 'lucide-react'
import {
  api,
  ws,
  terminal,
  type Message,
  type Run,
  type Conversation,
  type Dataset,
  type Result,
} from '../api/client'
import { ErrorBox, Loading, stages, statuses } from './Common'
import { ResultCard } from './ResultCard'
import { ResultActions } from './Reports'
import { useUI } from '../stores/ui'
import { Illustration } from './Illustration'

const pageSize = 12
const examplesMeta = [
  { label: '渠道排名', icon: ChartNoAxesColumn },
  { label: '趋势分析', icon: ChartSpline },
  { label: '近期概览', icon: CalendarDays },
  { label: '地区筛选', icon: MapPin },
]
export function Chat({
  wid,
  user,
  cid,
  ds,
  examples,
}: {
  wid: string
  user: string
  cid: string
  ds: Dataset
  examples: string[]
}) {
  const root = ws(wid),
    query = useQueryClient(),
    nav = useNavigate()
  const key = wid + '/' + (cid || 'new/' + ds.id),
    draft = useUI((s) => s.drafts[key] || ''),
    setDraft = useUI((s) => s.setDraft)
  const area = useRef<HTMLTextAreaElement>(null),
    scroll = useRef<HTMLDivElement>(null)
  const alive = useRef(true),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('')
  const retry = useRef<{ id: string; did: string; q: string; key: string } | null>(null)
  const messagesKey = [user, wid, 'messages', cid]
  const history = useInfiniteQuery({
    queryKey: messagesKey,
    enabled: !!cid,
    initialPageParam: '',
    queryFn: ({ pageParam }) =>
      api<Message[]>(
        root +
          '/conversations/' +
          encodeURIComponent(cid) +
          '/messages?latest=true&limit=' +
          pageSize +
          '&before=' +
          encodeURIComponent(pageParam),
      ),
    getNextPageParam: (page) => (page.length === pageSize ? page[0].id : undefined),
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchInterval: (q) => (q.state.data?.pages[0]?.some((m) => !terminal(m.run.status)) ? 3000 : false),
  })
  const list = history.data?.pages.slice().reverse().flat() || []
  const active = list.find((m) => m.role === 'user' && !terminal(m.run.status))?.run
  const last = list.at(-1)
  const refresh = () => query.invalidateQueries({ queryKey: messagesKey })
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  useEffect(() => {
    if (!last) return
    const box = scroll.current
    const latest = box?.querySelector<HTMLElement>('[data-turn="' + last.run.run_id + '"]')
    if (terminal(last.run.status)) void query.invalidateQueries({ queryKey: [user, wid, 'history'] })
    if (!box || !latest) return
    // Earlier cards may still be loading when a long conversation is opened.
    // Keep the last question in view until the user starts reading older turns.
    const align = () => {
      box.scrollTop += latest.getBoundingClientRect().top - box.getBoundingClientRect().top
    }
    const observer = new ResizeObserver(align)
    observer.observe(latest.parentElement!)
    const stop = () => observer.disconnect()
    const events = ['wheel', 'touchstart', 'pointerdown', 'keydown']
    for (const type of events) box.addEventListener(type, stop)
    return () => {
      stop()
      for (const type of events) box.removeEventListener(type, stop)
    }
  }, [last?.id])
  function fill(value: string) {
    setDraft(key, value)
    area.current?.focus()
  }
  async function submit() {
    const q = draft.trim()
    if (!q || busy || active) return
    setBusy(true)
    setError('')
    try {
      let id = cid || (retry.current?.did === ds.id && retry.current.id) || ''
      if (!id) {
        const c = await api<Conversation>(root + '/conversations', 'POST', { dataset_id: ds.id })
        id = c.id
        if (!alive.current) return
      }
      const attempt = retry.current
      const uuid = attempt?.id === id && attempt.q === q ? attempt.key : crypto.randomUUID()
      retry.current = { id, q, key: uuid, did: ds.id }
      await api<Run>(root + '/conversations/' + id + '/runs', 'POST', { question: q }, uuid)
      retry.current = null
      void query.invalidateQueries({ queryKey: [user, wid, 'history'] })
      void query.invalidateQueries({ queryKey: [user, wid, 'conversation', id] })
      if (!alive.current) return
      setDraft(key, '')
      if (cid) await refresh()
      else nav('/w/' + wid + '/chat/' + id)
    } catch (e) {
      setError((e as Error).message)
      if (cid) void refresh()
    } finally {
      setBusy(false)
    }
  }
  async function older() {
    const box = scroll.current!
    const anchor = box.querySelector<HTMLElement>('.question')
    const top = anchor?.getBoundingClientRect().top
    await history.fetchNextPage()
    requestAnimationFrame(() => {
      if (anchor?.isConnected && top !== undefined)
        box.scrollTop += anchor.getBoundingClientRect().top - top
    })
  }
  if (cid && history.isPending) return <Loading label="正在恢复会话…" />
  if (
    history.error &&
    (!history.data || ('status' in history.error && [403, 404].includes(Number(history.error.status))))
  )
    return <ErrorBox error={history.error} retry={refresh} />
  const empty = !list.length
  const composer = (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <textarea
        ref={area}
        value={draft}
        aria-label="分析问题"
        maxLength={2000}
        rows={empty ? 2 : 1}
        disabled={busy}
        onChange={(e) => setDraft(key, e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            void submit()
          }
        }}
        placeholder={
          active
            ? '任务完成后可继续提问'
            : empty
              ? '输入经营问题，例如：2026 年 6 月各渠道销售额排名'
              : '继续追问，例如“往前推一个月”或“沿用上上轮，只看门店”'
        }
      />
      {empty && (
        <details>
          <summary>试试跨月对比与深度分析</summary>
          <p>对比五月和六月各渠道销售额　·　深度分析六月销量</p>
          <small>请使用数据集范围内的月份。追问可引用本会话前两次成功查询的主查询条件。</small>
        </details>
      )}
      <div className="split">
        <small>
          <Database />
          {ds.date_min} 至 {ds.date_max}
        </small>
        <div className="actions">
          <small>{draft ? draft.length + '/2000' : 'Shift + Enter 换行'}</small>
          <button
            className="primary send"
            aria-label="发送分析"
            title="发送分析"
            disabled={!draft.trim() || busy || !!active}
          >
            {busy ? <LoaderCircle className="spin" /> : <ArrowUp />}
          </button>
        </div>
      </div>
    </form>
  )
  return (
    <>
      <div className={'chat-scroll ' + (empty ? 'start' : '')} ref={scroll}>
        <div className="chat-width">
          {empty ? (
            <div className="welcome">
              <Illustration />
              <h1>今天想分析什么？</h1>
              <p>用一句话提问，查看经营指标、图表和查询依据。</p>
              {composer}
              {error && <ErrorBox error={error} dismiss={() => setError('')} />}
              {!!examples.length && (
                <>
                  <h3>试试这些问题</h3>
                  <div className="samples">
                    {examples.slice(0, 4).map((e, i) => {
                      const { label, icon: Icon } = examplesMeta[i]
                      return (
                        <button key={e} onClick={() => fill(e)}>
                          <span>
                            <Icon />
                          </span>
                          <div>
                            <b>{label}</b>
                            <p>{e}</p>
                          </div>
                          <ArrowUpRight />
                        </button>
                      )
                    })}
                  </div>
                </>
              )}
            </div>
          ) : (
            <>
              {history.hasNextPage && (
                <button className="older" disabled={history.isFetching} onClick={older}>
                  {history.isFetchingNextPage ? '正在加载…' : '加载更早消息'}
                </button>
              )}
              {history.error && <ErrorBox error={history.error} retry={refresh} />}
              {list.map((m) =>
                m.role === 'user' ? (
                  <div className="question" key={m.id} data-turn={m.run.run_id}>
                    <div>{m.content}</div>
                    {terminal(m.run.status) && (
                      <button onClick={() => fill(m.content)} disabled={busy}>
                        <RefreshCcw />
                        重新提问
                      </button>
                    )}
                  </div>
                ) : (
                  <Reply key={m.id} m={m} user={user} wid={wid} cid={cid} />
                ),
              )}
              {active && <Progress key={active.run_id} run={active} wid={wid} refresh={refresh} />}
            </>
          )}
        </div>
      </div>
      {!empty && (
        <div className="footer">
          <div className="chat-width">
            {error && <ErrorBox error={error} dismiss={() => setError('')} />}
            {composer}
          </div>
        </div>
      )}
      <div className="disclosure">固定演示数据 · 只读查询 · 分析结果可通过 SQL 与指标口径核对</div>
    </>
  )
}

function Progress({ run, wid, refresh }: { run: Run; wid: string; refresh: () => Promise<void> }) {
  const [stage, setStage] = useState(run.stage),
    [offline, setOffline] = useState(false),
    [error, setError] = useState(''),
    [cancel, setCancel] = useState(false)
  const path = ws(wid) + '/runs/' + run.run_id
  const ref = useRef(refresh)
  ref.current = refresh
  useEffect(() => {
    if (!window.EventSource) {
      setOffline(true)
      return
    }
    let cursor = 0,
      closed = false
    const es = new EventSource('/api/v1' + path + '/events')
    function receive(e: MessageEvent) {
      const id = Number(e.lastEventId)
      if (closed || !Number.isInteger(id) || id <= cursor) return
      const data = JSON.parse(e.data)
      if (data.run_id !== run.run_id) return
      cursor = id
      setStage(data.stage)
      setOffline(false)
      if (e.type === 'terminal') {
        closed = true
        es.close()
        void ref.current()
      }
    }
    for (const t of ['stage', 'queued', 'retry', 'terminal'])
      es.addEventListener(t, receive as EventListener)
    es.onopen = () => setOffline(false)
    // Native EventSource resumes using Last-Event-ID. The message query also polls
    // while active, including when an intermediary closes the stream permanently.
    es.onerror = () => {
      if (!closed) {
        setOffline(true)
        void ref.current()
      }
    }
    return () => {
      closed = true
      es.close()
    }
  }, [path])
  const cancelling = cancel || run.status === 'CANCEL_REQUESTED'
  const stopButton = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.isComposing && !document.querySelector('dialog[open],.menu-open')) {
        stopButton.current?.click()
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])
  return (
    <>
      <div className="progress" role="status">
        <LoaderCircle className="spin" />
        {cancelling
          ? '正在取消…'
          : offline
            ? '连接中断，正在重连并轮询状态…'
            : stages[stage] || statuses[run.status]}
        <button
          ref={stopButton}
          aria-keyshortcuts="Escape"
          title="按 Esc 取消任务"
          disabled={cancelling}
          onClick={async () => {
            setCancel(true)
            setError('')
            try {
              await api(path + '/cancel', 'POST')
              await refresh()
            } catch (e) {
              setError((e as Error).message)
              setCancel(false)
            }
          }}
        >
          <Square />
          取消任务
        </button>
      </div>
      {error && <ErrorBox error={error} />}
    </>
  )
}

function Reply({ m, user, wid, cid }: { m: Message; user: string; wid: string; cid: string }) {
  const run = m.run
  const result = useQuery({
    queryKey: [user, wid, 'result', cid, run.run_id],
    queryFn: () => api<Result>(ws(wid) + '/runs/' + run.run_id + '/result'),
    enabled: run.status === 'SUCCEEDED',
    staleTime: Infinity,
  })
  if (run.status === 'SUCCEEDED') {
    if (result.error) return <ErrorBox error={result.error} retry={() => result.refetch()} />
    if (!result.data) return <Loading label="正在加载结果…" />
    return (
      <ResultCard result={result.data}>
        <ResultActions user={user} wid={wid} result={result.data} />
      </ResultCard>
    )
  }
  return (
    <article className={'panel reply ' + run.status}>
      <h3>{run.status === 'NEEDS_CLARIFICATION' ? '需要澄清' : statuses[run.status]}</h3>
      <p>{m.content}</p>
      {run.error_code && <small>{run.error_code}</small>}
    </article>
  )
}
