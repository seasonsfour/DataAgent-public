import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, ws, type Semantic } from '../api/client'
import { ErrorBox } from './Common'

export function Knowledge({
  data,
  wid,
  user,
  admin,
}: {
  data: Semantic
  wid: string
  user: string
  admin: boolean
}) {
  const docs = data.articles || [],
    qc = useQueryClient()
  const [title, setTitle] = useState(''),
    [body, setBody] = useState(''),
    [metric, setMetric] = useState(data.metrics[0].id)
  const existing = docs.find((d) => d.title === title.trim())
  const [fileError, setFileError] = useState('')
  const [reading, setReading] = useState(false)
  async function importFile(file: File) {
    setFileError('')
    if (!/\.(md|txt)$/i.test(file.name) || file.size > 12003) {
      setFileError('请选择不超过 3000 字的 UTF-8 Markdown 或文本文件。')
      return
    }
    setReading(true)
    try {
      const content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()).trim()
      if (!content || content.length > 3000 || content.includes('\0')) {
        setFileError('文档需要包含 1 至 3000 个有效文本字符。')
        return
      }
      setTitle(file.name.replace(/\.[^.]+$/, '').slice(0, 60))
      setBody(content)
    } catch {
      setFileError('读取失败，请确认文件使用 UTF-8 编码。')
    } finally {
      setReading(false)
    }
  }
  const save = useMutation({
    mutationFn: (remove: boolean) =>
      api(ws(wid) + '/admin/datasets/' + data.id + '/versions', 'POST', {
        base_version: data.semantic_version,
        title,
        body,
        metric,
        remove,
      }),
    onSuccess: () =>
      Promise.all(
        ['semantic', 'datasets', 'versions'].map((k) => qc.invalidateQueries({ queryKey: [user, wid, k] })),
      ),
  })
  if (!admin && !docs.length) return null
  return (
    <details className="panel brief">
      <summary>业务知识库 · {docs.length} 篇</summary>
      {docs.map((d) => (
        <details key={d.title}>
          <summary>{d.title}</summary>
          <p style={{ whiteSpace: 'pre-wrap' }}>{d.body}</p>
          {admin && (
            <button
              className="outline"
              onClick={() => {
                setTitle(d.title)
                setBody(d.body)
                setMetric(d.metric)
              }}
            >
              编辑文档
            </button>
          )}
        </details>
      ))}
      {admin && (
        <form
          className="dictionary-form"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate(false)
          }}
        >
          <label>
            从本机导入草稿（.md 或 .txt，UTF-8，最多 3000 字）
            <input
              type="file"
              accept=".md,.txt"
              aria-label="导入知识文档"
              disabled={reading || save.isPending}
              onChange={(e) => {
                const file = e.currentTarget.files?.[0]
                e.currentTarget.value = ''
                if (file) void importFile(file)
              }}
            />
          </label>
          {fileError && (
            <p role="alert" className="warning">
              {fileError}
            </p>
          )}
          <div className="report-tools">
            <input
              aria-label="文档标题"
              placeholder="文档标题"
              maxLength={60}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <select aria-label="关联指标" value={metric} onChange={(e) => setMetric(e.target.value)}>
              {data.metrics.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
          </div>
          <textarea
            aria-label="文档正文"
            placeholder="填写业务规则、统计说明或常见问题，请勿填写个人信息或凭证"
            rows={4}
            maxLength={3000}
            value={body}
            onChange={(e) => setBody(e.target.value)}
          />
          <div className="report-tools">
            <button className="primary" disabled={reading || save.isPending || !body.trim() || !title.trim()}>
              {existing ? '更新同名文档' : '发布文档'}
            </button>
            {existing && (
              <button
                type="button"
                className="outline"
                disabled={save.isPending}
                onClick={() => save.mutate(true)}
              >
                移除文档
              </button>
            )}
            发布后生成新词典版本，可恢复历史版本。
          </div>
          {save.error && <ErrorBox error={save.error} />}
        </form>
      )}
    </details>
  )
}
