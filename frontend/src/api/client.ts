export type Membership = { workspace_id: string; name: string; role: 'admin' | 'analyst' }
export type Profile = { id: string; email: string; csrf_token: string; memberships: Membership[] }
export type Dataset = {
  id: string
  name: string
  snapshot_id: string
  date_min: string
  date_max: string
  semantic_version: number
}
export type Conversation = { id: string; title: string; dataset_id: string; created_at: string }
export type HistoryEntry = Conversation & {
  updated_at: string
  last_status: string | null
  last_question: string | null
  turns: number
}
export type Run = {
  run_id: string
  status: string
  stage: string
  message?: string
  error_code?: string
  result_available: boolean
}
export type Message = { id: string; role: string; content: string; created_at: string; run: Run }
export type Metric = {
  id: string
  label: string
  unit: string
  definition: string
  aliases?: string[]
  custom_aliases?: string[]
  view_note?: string
  note?: string
}
export type Article = { title: string; body: string; metric: string }
export type Citation = Article & {
  paragraph: number
  offset: number
  reason: string
}
export type Result = {
  run_id: string
  snapshot_id: string
  semantic_version: number
  metrics: Metric[]
  date_range: { start: string; end_exclusive: string }
  columns: { key: string; label: string; type: string; unit?: string }[]
  rows: (string | number | null)[][]
  chart: { type: string; x?: string; y?: string[] }
  summary: string
  scope?: string
  query: { sql: string; params: Record<string, unknown>; duration_ms: number }
  corrections?: string[]
  references?: Citation[]
  analysis?: {
    mode: 'compare' | 'explore'
    steps: (Pick<Result, 'query' | 'date_range' | 'rows' | 'columns'> & {
      title: string
    })[]
    notes: string[]
    rows?: Result['rows']
  }
  row_count: number
  truncated: boolean
  filters: unknown[]
}
export type SharedResult = Omit<Result, 'query' | 'run_id' | 'analysis' | 'corrections' | 'references'>
export type Semantic = Dataset & {
  description?: string
  articles?: Article[]
  metrics: Metric[]
  dimensions: Record<string, string>
  filter_values: Record<string, string[]>
  examples: string[]
  timezone: string
}
export type AdminRun = {
  run_id: string
  trace_id?: string
  created_at: string
  status: string
  stage: string
  attempt: number
  error_code?: string
  duration_ms: number | null
  queue_ms: number | null
  provider: string | null
  tokens: number | null
  estimated_cost: number
  spans: { attempt: number; node: string; elapsed_ms: number; status: string }[]
  calls: {
    status: string
    model: string
    input_tokens: number | null
    output_tokens: number | null
    estimated_cost: number
  }[]
}
export type AdminData = {
  counts: Record<string, number>
  errors: Record<string, number>
  items: AdminRun[]
  total: number
  matched: number
  stats: {
    sample_size: number
    p50_ms: number | null
    p95_ms: number | null
    queue_p95_ms: number | null
    success_rate: number | null
    model_calls: number
    tokens: number | null
    estimated_cost: number
  }
}
export type Member = { user_id: string; email: string; role: 'admin' | 'analyst' }

let csrf = ''
export function setCsrf(value: string) {
  csrf = value
}
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string,
  ) {
    super(message)
  }
}
export async function api<T>(path: string, method = 'GET', body?: unknown, key?: string): Promise<T> {
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const session = csrf
  if (method !== 'GET' && session) headers['X-CSRF-Token'] = session
  if (key) headers['Idempotency-Key'] = key
  let res: Response
  try {
    res = await fetch('/api/v1' + path, {
      method,
      credentials: 'same-origin',
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('暂时无法连接服务器，请检查网络后重试。', 0, 'NETWORK')
  }
  const data = await res.json().catch(() => null)
  if (!res.ok || data === null) {
    if (session && session === csrf && res.status === 401 && path !== '/auth/login')
      window.dispatchEvent(new Event('session-expired'))
    throw new ApiError(
      data?.error?.message || '服务暂时不可用，请稍后重试。',
      res.status,
      data?.error?.code || 'HTTP_ERROR',
    )
  }
  return data as T
}
export const terminal = (s: string) =>
  ['SUCCEEDED', 'FAILED', 'REJECTED', 'NEEDS_CLARIFICATION', 'CANCELLED'].includes(s)
export const ws = (wid: string) => '/workspaces/' + encodeURIComponent(wid)
