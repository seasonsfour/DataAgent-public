import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronLeft, ChevronRight, LoaderCircle, RefreshCw, Search, X } from 'lucide-react'
export const stages: Record<string, string> = {
  queued: '等待执行',
  context: '加载上下文',
  sales_agent: '销售分析',
  refund_agent: '退款分析',
  review_agent: '核对口径',
  interpret: '解析问题',
  resume: '从已保存节点恢复',
  validate: '验证指标与日期',
  compile: '编译 SQL',
  guard: '安全校验',
  execute: '执行只读查询',
  visualize: '生成图表',
  analysis_1: '查询对照数据',
  analysis_2: '核对分组并下钻',
  analysis_3: '复核拆解结果',
  persist: '保存结果',
  terminal: '处理完成',
}
export const statuses: Record<string, string> = {
  QUEUED: '排队中',
  RUNNING: '执行中',
  CANCEL_REQUESTED: '取消中',
  SUCCEEDED: '已成功',
  NEEDS_CLARIFICATION: '待澄清',
  REJECTED: '已拒绝',
  FAILED: '已失败',
  CANCELLED: '已取消',
}
export function Status({ value }: { value: string | null }) {
  return (
    <span className={'status ' + (value || 'EMPTY')}>{value ? statuses[value] || value : '暂无任务'}</span>
  )
}
export function StatusFilter({ value, onChange }: { value: string; onChange: (s: string) => void }) {
  return (
    <select aria-label="筛选任务状态" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">全部状态</option>
      <option value="ACTIVE">所有活动任务</option>
      {Object.entries(statuses).map(([v, label]) => (
        <option key={v} value={v}>
          {label}
        </option>
      ))}
    </select>
  )
}
export function Loading({ label = '加载中…' }: { label?: string }) {
  return (
    <div className="loading" role="status">
      <LoaderCircle className="spin" />
      {label}
    </div>
  )
}
export function ErrorBox({
  error,
  retry,
  dismiss,
}: {
  error: Error | string
  retry?: () => void
  dismiss?: () => void
}) {
  return (
    <div role="alert" className="error">
      <span>{typeof error === 'string' ? error : error.message}</span>
      {retry && (
        <button onClick={retry}>
          <RefreshCw />
          重试
        </button>
      )}
      {dismiss && (
        <button aria-label="关闭提示" onClick={dismiss}>
          <X />
        </button>
      )}
    </div>
  )
}
export function Dialog({
  title,
  close,
  children,
}: {
  title: string
  close: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = ref.current!
    element.showModal()
    return () => element.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
    >
      <div className="split">
        <h2>{title}</h2>
        <button className="icon" onClick={close} aria-label="关闭">
          <X />
        </button>
      </div>
      {children}
    </dialog>
  )
}
export function Pager({
  page,
  more,
  setPage,
  total,
}: {
  page: number
  more: boolean
  setPage: (n: number) => void
  total?: number
}) {
  return (
    <div className="pager">
      <span>
        {total != null ? '共 ' + total + ' 条 · ' : ''}第 {page + 1} 页
      </span>
      <button className="icon" aria-label="上一页" onClick={() => setPage(page - 1)} disabled={!page}>
        <ChevronLeft />
      </button>
      <button className="icon" aria-label="下一页" onClick={() => setPage(page + 1)} disabled={!more}>
        <ChevronRight />
      </button>
    </div>
  )
}
export function Filter({
  label,
  change,
  max = 120,
}: {
  label: string
  change: (q: string) => void
  max?: number
}) {
  const [value, set] = useState('')
  const fn = useRef(change)
  fn.current = change
  useEffect(() => {
    const id = setTimeout(() => fn.current(value.trim()), 250)
    return () => clearTimeout(id)
  }, [value])
  return (
    <label className="filter">
      <Search />
      <input
        type="search"
        aria-label={label}
        placeholder={label}
        maxLength={max}
        value={value}
        onChange={(e) => set(e.target.value)}
      />
    </label>
  )
}
export function localTime(value: string, withYear = false) {
  const d = new Date(/(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z')
  return d.toLocaleString('zh-CN', {
    year: withYear ? 'numeric' : undefined,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}
export function Logo() {
  return (
    <div className="brand">
      <svg viewBox="0 0 36 36" aria-hidden="true">
        <rect width="36" height="36" rx="10" fill="currentColor" />
        <path d="M8 24V14l5-3v13zm8 0V9l5-3v18zm8 0V15l5-3v12z" fill="white" />
        <path d="M8 27h21" stroke="white" strokeWidth="2" strokeLinecap="round" />
      </svg>
      DataAgent
    </div>
  )
}
