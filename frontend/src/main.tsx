import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Routes, Route, Navigate, useNavigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ArrowRight, Eye, EyeOff, LockKeyhole, Mail } from 'lucide-react'
import { api, ApiError, setCsrf, type Profile } from './api/client'
import { ErrorBox, Loading, Logo } from './components/Common'
import { Illustration } from './components/Illustration'
import { Workspace } from './components/Workspace'
import { useUI } from './stores/ui'
import './styles.css'

const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 15000 } } })
function Login({ login, expired }: { login: (p: Profile) => void; expired: boolean }) {
  const [email, setEmail] = useState('analyst.a@demo.local'),
    [password, setPassword] = useState('')
  const [show, setShow] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('')
  return (
    <div className="login">
      <section className="login-art">
        <Logo />
        <div className="intro">
          <h1>
            用自然语言，
            <br />
            <span>读懂经营数据。</span>
          </h1>
          <p>从一句提问开始，查看图表、指标口径与查询明细。</p>
        </div>
        <Illustration />
        <div className="login-foot">DataAgent &nbsp; / &nbsp; 经营分析平台</div>
      </section>
      <section className="login-form">
        <form
          onSubmit={async (e) => {
            e.preventDefault()
            if (busy) return
            setBusy(true)
            setError('')
            try {
              login(await api<Profile>('/auth/login', 'POST', { email, password }))
            } catch (e) {
              setError((e as Error).message)
            } finally {
              setBusy(false)
            }
          }}
        >
          <Logo />
          <h2>登录工作台</h2>
          <p>使用工作空间账号继续分析</p>
          {expired && !error && <p role="status">登录已过期，请重新登录。</p>}
          <label htmlFor="email">邮箱</label>
          <div className="input-icon">
            <Mail />
            <input
              id="email"
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </div>
          <label htmlFor="password">密码</label>
          <div className="input-icon">
            <LockKeyhole />
            <input
              id="password"
              type={show ? 'text' : 'password'}
              autoComplete="current-password"
              placeholder="请输入密码"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
            <button
              type="button"
              className="icon"
              aria-label={show ? '隐藏密码' : '显示密码'}
              onClick={() => setShow(!show)}
            >
              {show ? <EyeOff /> : <Eye />}
            </button>
          </div>
          {error && <ErrorBox error={error} />}
          <button className="primary" disabled={busy}>
            {busy ? '登录中…' : '登录'}
            <ArrowRight />
          </button>
          <div className="demo">
            <span>演示账号</span>
            {['analyst', 'admin'].map((role) => (
              <button
                type="button"
                key={role}
                aria-pressed={email === role + '.a@demo.local'}
                onClick={() => {
                  setEmail(role + '.a@demo.local')
                  setPassword('')
                  setError('')
                }}
              >
                {role === 'admin' ? '管理员' : '分析员'}
              </button>
            ))}
          </div>
        </form>
      </section>
    </div>
  )
}

function App() {
  const [profile, setProfile] = useState<Profile | null>(null),
    [ready, setReady] = useState(false)
  const [expired, setExpired] = useState(false),
    [error, setError] = useState('')
  const nav = useNavigate()
  const generation = useRef(0)
  function reset(p: Profile | null) {
    generation.current++
    qc.clear()
    useUI.getState().reset()
    setCsrf(p?.csrf_token || '')
    setProfile(p)
    setError('')
  }
  useEffect(() => {
    api<Profile>('/auth/me')
      .then(reset)
      .catch((e) => {
        if (e.status !== 401) setError(e.message)
      })
      .finally(() => setReady(true))
    function expire() {
      reset(null)
      setExpired(true)
      nav('/login', { replace: true })
    }
    window.addEventListener('session-expired', expire)
    return () => window.removeEventListener('session-expired', expire)
  }, [])
  async function logout() {
    try {
      await api('/auth/logout', 'POST')
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) {
        setError((e as Error).message)
        return
      }
    }
    reset(null)
    setExpired(false)
    nav('/login', { replace: true })
  }
  async function refresh() {
    const initial = generation.current
    const p = await api<Profile>('/auth/me')
    if (initial !== generation.current) return
    if (p.id !== profile?.id || p.csrf_token !== profile.csrf_token) {
      reset(p)
      nav('/', { replace: true })
    } else setProfile(p)
  }
  useEffect(() => {
    if (!profile) return
    const check = () => {
      if (!document.hidden) void refresh().catch(() => {})
    }
    window.addEventListener('focus', check)
    return () => window.removeEventListener('focus', check)
  }, [profile])
  if (!ready) return <Loading />
  if (!profile) {
    if (error) return <ErrorBox error={error} retry={() => location.reload()} />
    return (
      <Login
        expired={expired}
        login={(p) => {
          reset(p)
          setExpired(false)
          const shared =
            p.memberships.some(
              (m) => location.pathname === '/w/' + encodeURIComponent(m.workspace_id) + '/reports',
            ) && /^[a-f0-9-]{36}$/.test(new URLSearchParams(location.search).get('share') || '')
          if (!shared) nav('/', { replace: true })
        }}
      />
    )
  }
  const home = profile.memberships[0]
  if (!home)
    return (
      <div className="loading">
        没有可用的工作空间。<button onClick={logout}>退出登录</button>
      </div>
    )
  return (
    <>
      {error && <ErrorBox error={error} dismiss={() => setError('')} />}
      <Routes>
        <Route
          path="/w/:wid/*"
          element={<Workspace profile={profile} logout={logout} refresh={refresh} />}
        />
        <Route path="*" element={<Navigate to={'/w/' + home.workspace_id + '/chat'} replace />} />
      </Routes>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={qc}>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </QueryClientProvider>,
)
