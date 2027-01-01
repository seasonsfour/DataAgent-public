import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Pencil, Trash2, MessageSquareText, SearchX } from 'lucide-react'
import { api, terminal, ws, type Conversation, type Dataset, type HistoryEntry } from '../api/client'
import { Dialog, ErrorBox, Filter, Loading, localTime, Pager, Status, StatusFilter } from './Common'

export type Edit = { conversation: Conversation; action: 'rename' | 'delete' }
type OnEdit = (edit: Edit) => void
export function Actions({ conversation, edit }: { conversation: Conversation; edit: OnEdit }) {
  return (
    <div className="actions">
      <button
        className="icon"
        title="重命名"
        aria-label="重命名"
        onClick={() => edit({ conversation, action: 'rename' })}
      >
        <Pencil />
      </button>
      <button
        className="icon danger"
        title="删除会话"
        aria-label="删除会话"
        onClick={() => edit({ conversation, action: 'delete' })}
      >
        <Trash2 />
      </button>
    </div>
  )
}
export function ConversationDialog({
  edit,
  close,
  changed,
  wid,
}: {
  edit: Edit
  close: () => void
  changed: (cid: string, deleted: boolean) => void
  wid: string
}) {
  const [title, setTitle] = useState(edit.conversation.title),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('')
  const remove = edit.action === 'delete'
  return (
    <Dialog
      title={remove ? '删除会话' : '重命名会话'}
      close={() => {
        if (!busy) close()
      }}
    >
      <form
        onSubmit={async (e) => {
          e.preventDefault()
          if (busy || (!remove && !title.trim())) return
          setBusy(true)
          setError('')
          try {
            await api(
              ws(wid) + '/conversations/' + edit.conversation.id,
              remove ? 'DELETE' : 'PATCH',
              remove ? undefined : { title: title.trim() },
            )
            changed(edit.conversation.id, remove)
          } catch (e) {
            setError((e as Error).message)
            setBusy(false)
          }
        }}
      >
        {remove ? (
          <p>删除「{title}」后将无法查看历史消息和结果，进行中的任务也会取消。</p>
        ) : (
          <input
            autoFocus
            aria-label="会话标题"
            required
            maxLength={120}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        )}
        {error && <ErrorBox error={error} />}
        <div className="dialog-actions">
          <button className="outline" type="button" disabled={busy} onClick={close}>
            取消
          </button>
          <button
            className={'primary ' + (remove ? 'destructive' : '')}
            disabled={busy || (!remove && !title.trim())}
          >
            {remove ? '确认删除' : '保存'}
          </button>
        </div>
      </form>
    </Dialog>
  )
}
const size = 12
export function HistoryPage({
  wid,
  user,
  datasets,
  edit,
}: {
  wid: string
  user: string
  datasets: Dataset[]
  edit: OnEdit
}) {
  const [page, setPage] = useState(0),
    [q, setQ] = useState(''),
    [status, setStatus] = useState(''),
    [did, setDid] = useState('')
  const params = new URLSearchParams({
    q,
    status,
    dataset_id: did,
    limit: String(size + 1),
    offset: String(page * size),
  })
  const query = useQuery({
    queryKey: [user, wid, 'history', params.toString()],
    queryFn: () => api<HistoryEntry[]>(ws(wid) + '/conversations?' + params),
    staleTime: 0,
    refetchInterval: (q) =>
      q.state.data?.some((r) => r.last_status && !terminal(r.last_status)) ? 5000 : false,
  })
  const rows = query.data
  useEffect(() => {
    if (rows && !rows.length && page) setPage(page - 1)
  }, [rows, page])
  return (
    <section className="scroll">
      <div className="page">
        <h1>历史记录</h1>
        <p className="muted">查看个人会话，继续上次的分析。</p>
        <div className="toolbar">
          <Filter
            label="搜索会话标题或提问"
            change={(term) => {
              if (term !== q) {
                setQ(term)
                setPage(0)
              }
            }}
          />
          <StatusFilter
            value={status}
            onChange={(s) => {
              setStatus(s)
              setPage(0)
            }}
          />
          {datasets.length > 1 && (
            <select
              aria-label="筛选数据集"
              value={did}
              onChange={(e) => {
                setDid(e.target.value)
                setPage(0)
              }}
            >
              <option value="">全部数据集</option>
              {datasets.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          )}
        </div>
        {query.error ? (
          <ErrorBox error={query.error} retry={() => query.refetch()} />
        ) : !rows ? (
          <Loading />
        ) : !rows.length ? (
          <div className="empty">
            <SearchX />
            {q || status || did ? '没有符合条件的会话' : '暂无历史记录'}
          </div>
        ) : (
          <div className="panel history-list">
            {rows.slice(0, size).map((row) => (
              <article key={row.id}>
                <Link to={'/w/' + wid + '/chat/' + row.id}>
                  <MessageSquareText />
                  <div>
                    <h3>{row.title}</h3>
                    {row.last_question && row.last_question !== row.title && <p>{row.last_question}</p>}
                    <small>
                      {localTime(row.updated_at, true)} · {row.turns} 轮 ·{' '}
                      {datasets.find((d) => d.id === row.dataset_id)?.name}
                    </small>
                  </div>
                </Link>
                <Status value={row.last_status} />
                <Actions conversation={row} edit={edit} />
              </article>
            ))}
          </div>
        )}
        {(!!page || (!!rows && rows.length > size)) && (
          <Pager page={page} more={!!rows && rows.length > size} setPage={setPage} />
        )}
      </div>
    </section>
  )
}
