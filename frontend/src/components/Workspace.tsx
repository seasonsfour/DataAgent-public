import { Knowledge } from './Knowledge'
import { useEffect, useState } from 'react'
import { Link, Navigate, useLocation, useNavigate, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  Bookmark,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Database,
  History,
  LogOut,
  Menu,
  MessageSquare,
  Plus,
  Users,
  PanelsTopLeft,
  X,
} from 'lucide-react'
import {
  api,
  ws,
  type Dataset,
  type Profile,
  type Membership,
  type Conversation,
  type HistoryEntry,
  type Semantic,
} from '../api/client'
import { ErrorBox, Loading, Logo } from './Common'
import { Chat } from './Chat'
import { HistoryPage, ConversationDialog, Actions, type Edit } from './History'
import { Members, Runs } from './Admin'
import { useUI } from '../stores/ui'
import { Reports } from './Reports'
import { DictionaryEditor } from './DictionaryEditor'
import { Sources } from './Sources'

interface Props {
  profile: Profile
  logout: () => void
  refresh: () => Promise<void>
}
export function Workspace(props: Props) {
  const { wid } = useParams()
  const membership = props.profile.memberships.find((m) => m.workspace_id === wid)
  if (!membership) return <Navigate replace to="/" />
  return <Shell {...props} key={props.profile.id + wid} membership={membership} />
}
function Shell({ profile, logout, refresh, membership }: Props & { membership: Membership }) {
  const { workspace_id: wid, name, role } = membership
  const user = profile.id,
    base = ws(wid),
    path = '/w/' + encodeURIComponent(wid) + '/'
  const nav = useNavigate(),
    loc = useLocation(),
    qc = useQueryClient()
  const [section, id = '', extra] = loc.pathname.slice(path.length).split('/')
  const cid = section === 'chat' ? id : '',
    page = section === 'admin' ? section + '/' + id : section
  const [menu, setMenu] = useState(false),
    [dataset, setDataset] = useState(''),
    [edit, setEdit] = useState<Edit | null>(null)
  const setDraft = useUI((state) => state.setDraft)
  const pages = [
    { key: 'chat', label: '分析工作台', icon: PanelsTopLeft },
    { key: 'history', label: '历史记录', icon: History },
    { key: 'reports', label: '我的报告', icon: Bookmark },
    { key: 'datasets', label: '数据字典', icon: BookOpen },
    ...(role === 'admin'
      ? [
          { key: 'admin/runs', label: '运行控制台', icon: Activity },
          { key: 'admin/sources', label: '数据源管理', icon: Database },
          { key: 'admin/members', label: '成员管理', icon: Users },
        ]
      : []),
  ]
  const current = pages.find((p) => p.key === page)
  const db = useQuery({
    queryKey: [user, wid, 'datasets'],
    queryFn: () => api<Dataset[]>(base + '/datasets'),
  })
  const recent = useQuery({
    queryKey: [user, wid, 'history', 'recent'],
    queryFn: () => api<HistoryEntry[]>(base + '/conversations?limit=12'),
  })
  const conversation = useQuery({
    queryKey: [user, wid, 'conversation', cid],
    queryFn: () => api<Conversation>(base + '/conversations/' + encodeURIComponent(cid)),
    enabled: !!cid,
    staleTime: 0,
  })
  const selected =
    conversation.data?.dataset_id || db.data?.find((d) => d.id === dataset)?.id || db.data?.[0]?.id || ''
  const ds = db.data?.find((d) => d.id === selected)
  const sem = useQuery({
    queryKey: [user, wid, 'semantic', selected],
    queryFn: () => api<Semantic>(base + '/datasets/' + encodeURIComponent(selected) + '/semantic'),
    enabled: !!selected && (page === 'datasets' || page === 'chat'),
  })
  useEffect(() => {
    setMenu(false)
  }, [loc.key])
  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenu(false)
    }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [])
  function newChat(example = '') {
    setDataset(selected)
    setDraft(wid + '/new/' + selected, example)
    nav(path + 'chat')
    setMenu(false)
  }
  function changed(target: string, deleted: boolean) {
    if (deleted) {
      setDraft(wid + '/' + target, '')
      if (cid === target) nav(path + 'chat', { replace: true })
      qc.removeQueries({ queryKey: [user, wid, 'messages', target] })
      qc.removeQueries({ queryKey: [user, wid, 'result', target] })
      qc.removeQueries({ queryKey: [user, wid, 'conversation', target] })
    } else void qc.invalidateQueries({ queryKey: [user, wid, 'conversation', target] })
    void qc.invalidateQueries({ queryKey: [user, wid, 'history'] })
    void qc.invalidateQueries({ queryKey: [user, wid, 'reports'] })
    setEdit(null)
  }
  if (!current || extra || (section !== 'chat' && section !== 'admin' && id))
    return <Navigate to={path + 'chat'} replace />
  return (
    <div className={'shell ' + (menu ? 'menu-open' : '')}>
      {menu && <button className="overlay" aria-label="关闭导航" onClick={() => setMenu(false)} />}
      <aside>
        <div className="split">
          <Logo />
          <button className="icon mobile" aria-label="收起导航" onClick={() => setMenu(false)}>
            <X />
          </button>
        </div>
        <button className="primary new" onClick={() => newChat()}>
          <Plus />
          新建分析
        </button>
        <nav>
          {pages.map((p) => (
            <Link key={p.key} aria-current={page === p.key && !cid ? 'page' : undefined} to={path + p.key}>
              <p.icon />
              {p.label}
            </Link>
          ))}
        </nav>
        <div className="recent-title split">
          最近分析
          <Link to={path + 'history'}>
            全部
            <ChevronRight />
          </Link>
        </div>
        <div className="recent">
          {recent.isPending ? (
            <Loading />
          ) : recent.error ? (
            <ErrorBox error={recent.error} retry={() => recent.refetch()} />
          ) : !recent.data?.length ? (
            <small>还没有分析记录</small>
          ) : (
            recent.data.map((c) => (
              <div key={c.id} className={cid === c.id ? 'selected' : ''}>
                <Link title={c.title} to={path + 'chat/' + c.id}>
                  <MessageSquare />
                  <span>{c.title}</span>
                </Link>
              </div>
            ))
          )}
        </div>
        <div className="account">
          <span className="avatar">{profile.email[0].toUpperCase()}</span>
          <div>
            <b title={profile.email}>{profile.email.split('@')[0]}</b>
            <small>{role === 'admin' ? '管理员' : '分析员'}</small>
          </div>
          <button className="icon" onClick={logout} aria-label="退出登录" title="退出登录">
            <LogOut />
          </button>
        </div>
      </aside>
      <main>
        <header>
          <button className="icon mobile" aria-label="展开导航" onClick={() => setMenu(true)}>
            <Menu />
          </button>
          <div className="breadcrumb">
            <label className="sizer">
              {name}
              {profile.memberships.length > 1 && <ChevronDown />}
              <select
                aria-label="工作空间"
                value={wid}
                disabled={profile.memberships.length === 1}
                onChange={(e) => nav('/w/' + e.target.value + '/chat')}
              >
                {profile.memberships.map((m) => (
                  <option key={m.workspace_id} value={m.workspace_id}>
                    {m.name}
                  </option>
                ))}
              </select>
            </label>
            <ChevronRight />
            <b>{current.label}</b>
          </div>
          {(page === 'chat' || page === 'datasets') && ds && (
            <label className="sizer picker" title={cid ? '本次会话的数据集已固定' : ds.name}>
              <Database />
              <span>{ds.name}</span>
              {!cid && db.data!.length > 1 && <ChevronDown />}
              <select
                value={selected}
                disabled={!!cid || db.data!.length < 2}
                aria-label="数据集"
                onChange={(e) => setDataset(e.target.value)}
              >
                {db.data!.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>
          )}
        </header>
        {page === 'admin/sources' ? (
          <Sources user={user} wid={wid} />
        ) : page === 'reports' ? (
          <Reports
            datasets={db.data || []}
            wid={wid}
            user={user}
            share={new URLSearchParams(loc.search).get('share')}
          />
        ) : page === 'admin/runs' ? (
          <Runs user={user} wid={wid} />
        ) : page === 'admin/members' ? (
          <Members user={user} wid={wid} refresh={refresh} />
        ) : page === 'history' ? (
          <HistoryPage user={user} wid={wid} datasets={db.data || []} edit={setEdit} />
        ) : db.isPending || (cid && conversation.isPending) ? (
          <Loading />
        ) : db.error ? (
          <ErrorBox error={db.error} retry={() => db.refetch()} />
        ) : conversation.error ? (
          <ErrorBox error={conversation.error} retry={() => conversation.refetch()} />
        ) : !ds ? (
          <div className="empty">没有可用的数据集，请联系管理员。</div>
        ) : page === 'datasets' ? (
          sem.error ? (
            <ErrorBox error={sem.error} retry={() => sem.refetch()} />
          ) : sem.data ? (
            <Dictionary data={sem.data} ask={newChat} admin={role === 'admin'} wid={wid} user={user} />
          ) : (
            <Loading />
          )
        ) : (
          <>
            {conversation.data && (
              <div className="conversation-heading split">
                <b title={conversation.data.title}>{conversation.data.title}</b>
                <Actions conversation={conversation.data} edit={setEdit} />
              </div>
            )}
            <Chat
              key={wid + '/' + selected + '/' + cid}
              wid={wid}
              user={user}
              cid={cid}
              ds={ds}
              examples={sem.data?.examples || []}
            />
          </>
        )}
      </main>
      {edit && <ConversationDialog wid={wid} edit={edit} close={() => setEdit(null)} changed={changed} />}
    </div>
  )
}

function Dictionary({
  data: s,
  ask,
  admin,
  wid,
  user,
}: {
  data: Semantic
  ask: (q: string) => void
  admin: boolean
  wid: string
  user: string
}) {
  return (
    <section className="scroll">
      <div className="page">
        <h1>数据字典</h1>
        <p className="muted">
          {s.name} · {s.date_min} 至 {s.date_max} · {s.timezone}
        </p>
        <div className="meta">
          数据快照 {s.snapshot_id}　语义版本 v{s.semantic_version}
        </div>
        {admin && <DictionaryEditor key={s.id + '/' + s.semantic_version} data={s} wid={wid} user={user} />}
        <p className="muted">{s.description}</p>
        <Knowledge data={s} key={'docs/' + s.id + '/' + s.semantic_version} wid={wid} user={user} admin={admin} />
        <MetricSearch key={'search/' + s.id + '/' + s.semantic_version} user={user} wid={wid} data={s} />
        <h2>指标口径</h2>
        <div className="dictionary">
          {s.metrics.map((m) => (
            <article className="panel" key={m.id}>
              <div className="split">
                <h3>{m.label}</h3>
                <span className="chip">{m.unit}</span>
              </div>
              <p>{m.definition}</p>
              {m.note && <p>业务备注　{m.note}</p>}
              {m.view_note && <p>视图说明　{m.view_note}</p>}
              <small>
                {m.aliases?.join(' / ')} · {m.id}
              </small>
            </article>
          ))}
        </div>
        <h2>维度与可用筛选</h2>
        <div className="panel">
          {Object.entries(s.dimensions).map(([k, v]) => (
            <div className="dimension" key={k}>
              <b>{v}</b>
              {s.filter_values[k]?.join('　/　') || '按' + v + '汇总'}
            </div>
          ))}
        </div>
        <h2>示例问题</h2>
        {s.examples.map((e) => (
          <button className="sample-link" key={e} onClick={() => ask(e)}>
            {e}
            <ChevronRight />
          </button>
        ))}
      </div>
    </section>
  )
}

function MetricSearch({ user, wid, data }: { user: string; wid: string; data: Semantic }) {
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  const answer = useQuery({
    queryKey: [user, wid, 'semantic', data.id, data.semantic_version, term],
    queryFn: () =>
      api<{
        version: number
        items: Semantic['metrics']
        articles?: import('../api/client').Citation[]
      }>(ws(wid) + '/datasets/' + encodeURIComponent(data.id) + '/search?q=' + encodeURIComponent(term)),
    enabled: !!term,
  })
  return (
    <>
      <form
        className="report-tools"
        onSubmit={(e) => {
          e.preventDefault()
          setTerm(q.trim())
        }}
      >
        <input
          aria-label="检索指标口径"
          placeholder="搜索业务口径、备注或别名"
          maxLength={120}
          value={q}
          onChange={(e) => {
            setQ(e.target.value)
            setTerm('')
          }}
        />
        <button className="outline" disabled={!q.trim()}>
          检索词典
        </button>
      </form>
      {term &&
        (answer.error ? (
          <ErrorBox error={answer.error} />
        ) : !answer.data ? (
          <Loading />
        ) : (
          <div className="panel saved-report" aria-live="polite">
            <h3>匹配指标 · v{answer.data.version}</h3>
            {answer.data.items.map((m) => (
              <p key={m.id}>
                <b>{m.label}</b>　{m.definition} {m.note || ''} {m.view_note || ''}
              </p>
            ))}
            {answer.data.articles?.map((doc) => (
              <details key={doc.title}>
                <summary>{doc.title}</summary>
                <small>
                  {data.metrics.find((m) => m.id === doc.metric)?.label} · 第 {doc.paragraph} 段 ·{' '}
                  {doc.reason}
                </small>
                <p style={{ whiteSpace: 'pre-wrap' }}>{doc.body}</p>
              </details>
            ))}
            {!answer.data.items.length && !answer.data.articles?.length && <p>没有匹配的业务口径。</p>}
          </div>
        ))}
    </>
  )
}
