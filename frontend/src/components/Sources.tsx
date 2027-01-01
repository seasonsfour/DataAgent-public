import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ws } from '../api/client'
import { ErrorBox, Loading, localTime } from './Common'

type Source = {
  id: string
  name: string
  snapshot_id: string
  checked_at: string | null
  healthy: boolean | null
  decision: string
  managed: boolean
  enabled: boolean
}
export function Sources({ user, wid }: { user: string; wid: string }) {
  const path = ws(wid) + '/admin/sources'
  const qc = useQueryClient()
  const sources = useQuery({
    queryKey: [user, wid, 'sources'],
    queryFn: () => api<Source[]>(path),
    staleTime: 0,
  })
  const edit = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: string }) =>
      api(path + '/' + encodeURIComponent(id), 'PATCH', { decision }),
    onSuccess: () => qc.invalidateQueries({ queryKey: [user, wid] }),
  })
  return (
    <section className="scroll">
      <div className="page">
        <div className="split">
          <h1>数据源管理</h1>
          <button className="outline" onClick={() => sources.refetch()}>
            刷新状态
          </button>
        </div>
        <p className="muted">
          连接由部署人员在 Worker 注册。管理员仅可启用最近 24 小时内通过只读检查的数据源。
        </p>
        {edit.error && <ErrorBox error={edit.error} />}
        {sources.error ? (
          <ErrorBox error={sources.error} />
        ) : !sources.data ? (
          <Loading />
        ) : (
          sources.data.map((s) => (
            <article key={s.id} className="panel saved-report">
              <div className="split">
                <h3>{s.name}</h3>
                <span className="chip">
                  {s.enabled ? '已启用' : s.decision === 'pending' ? '待审批' : '已停用'}
                </span>
              </div>
              <p>快照　{s.snapshot_id}</p>
              <small>
                {s.checked_at
                  ? (s.healthy ? '上次检查正常' : '上次检查失败') + ' · ' + localTime(s.checked_at, true)
                  : '暂无连接检查记录'}
              </small>
              {s.managed && (
                <div className="report-tools">
                  {!s.enabled && (
                    <button
                      className="outline"
                      disabled={!s.healthy || edit.isPending}
                      onClick={() => edit.mutate({ id: s.id, decision: 'approved' })}
                    >
                      批准启用
                    </button>
                  )}
                  {s.decision !== 'rejected' && (
                    <button
                      disabled={edit.isPending}
                      onClick={() => edit.mutate({ id: s.id, decision: 'rejected' })}
                    >
                      {s.enabled ? '停用连接' : '拒绝启用'}
                    </button>
                  )}
                </div>
              )}
            </article>
          ))
        )}
      </div>
    </section>
  )
}
