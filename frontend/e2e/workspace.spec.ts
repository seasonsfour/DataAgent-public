import { expect } from '@playwright/test'
import type { Message } from '../src/api/client'
import { login, send, test } from './fixtures'

test('分析员通过示例查看图表与 SQL，刷新、重提、检索、重命名并删除个人会话', async ({ page }) => {
  await login(page)
  const nav = page.getByRole('navigation')
  await expect(nav.getByRole('link', { name: /运行控制台|成员管理/ })).toHaveCount(0)
  await page.goto('/w/workspace-a/admin/runs')
  await expect(page).toHaveURL(/\/w\/workspace-a\/chat$/)

  const question = '2026年6月各渠道销售额排名'
  await page.getByRole('button', { name: /渠道排名/ }).click()
  await expect(page.getByLabel('分析问题')).toHaveValue(question)
  const runId = await send(page)
  const graph = page.getByRole('img', { name: '分析图表' })
  await expect(graph.locator('canvas').first()).toBeVisible()
  await expect(page.getByRole('table').locator('tbody tr')).toHaveCount(3)
  const details = page.locator('main details')
  await details.getByText('查询证据与指标口径').click()
  await expect(details).toContainText('demo-a-2026h1-v1')
  await expect(details).toContainText('未扣除退款')
  await expect(details).toContainText('FROM v_paid_order_items')
  await expect(details).toContainText('2026-06-01')
  await expect(details).toContainText(runId)

  const conversationURL = page.url()
  await page.reload()
  await expect(graph.locator('canvas').first()).toBeVisible()
  await page.getByRole('button', { name: '重新提问' }).click()
  await expect(page.getByLabel('分析问题')).toHaveValue(question)

  await nav.getByRole('link', { name: '历史记录' }).click()
  const search = page.getByRole('searchbox', { name: '搜索会话标题或提问' })
  await search.fill('没有这条历史记录')
  await expect(page.getByText('没有符合条件的会话')).toBeVisible()
  await search.fill('渠道销售额')
  const article = page.getByRole('article').filter({ hasText: question })
  await article.getByRole('button', { name: '重命名' }).click()
  const dialog = page.getByRole('dialog')
  const title = '六月渠道 <b>复盘</b>'
  await dialog.getByLabel('会话标题').fill(title)
  await dialog.getByRole('button', { name: '保存' }).click()
  await expect(dialog).toHaveCount(0)
  await article.getByRole('heading', { name: title }).click()
  await expect(page).toHaveURL(conversationURL)
  await expect(graph).toBeVisible()

  await nav.getByRole('link', { name: '历史记录' }).click()
  await search.fill('六月渠道')
  await article.getByRole('button', { name: '删除会话' }).click()
  await dialog.getByRole('button', { name: '确认删除' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByText('没有符合条件的会话')).toBeVisible()
  await page.goto(conversationURL)
  await expect(page.getByRole('alert')).toContainText('会话不存在')
  await expect(graph).toHaveCount(0)
})

test('澄清后 SSE 中断，轮询恢复真实分析结果', async ({ page }) => {
  await login(page)
  await send(page, '销售额')
  await expect(page.getByRole('heading', { name: '需要澄清' })).toBeVisible()

  // The mock can finish before the browser's first read. Show two stale
  // snapshots to force the active state and its immediate disconnect refresh.
  // Subsequent polling and the result are served by the real test API.
  let reads = 0
  await page.route(/\/conversations\/[^/]+\/messages\?/, async (route) => {
    if (++reads > 2) return route.continue()
    const response = await route.fetch()
    const messages: Message[] = await response.json()
    const reply = messages.filter((m) => m.role === 'user').at(-1)!
    const prior = messages.filter((m) => m.run.run_id !== reply.run.run_id)
    const run = {
      ...reply.run,
      status: 'RUNNING',
      stage: 'interpret',
      message: null,
      result_available: false,
    }
    await route.fulfill({ response, json: [...prior, { ...reply, run }] })
  })
  // 204 closes EventSource permanently so a reconnect cannot hide a broken poll.
  await page.route(/\/runs\/[^/]+\/events$/, (route) => route.fulfill({ status: 204 }))
  const runId = await send(page, '2026年6月')
  await expect(page.getByText(/连接中断.*轮询/)).toBeVisible()
  await expect(page.getByRole('heading', { name: '分析结果' })).toBeVisible()
  expect(reads).toBeGreaterThanOrEqual(3)
  await expect(page.getByText(/连接中断.*轮询/)).toHaveCount(0)
  await page.getByText('查询证据与指标口径').click()
  const details = page.locator('main details')
  await expect(details).toContainText('已支付订单销售额')
  await expect(details).toContainText('2026-06-01')
  await expect(details).toContainText(runId)
})

test('管理员按任务 ID 和状态筛选，查看节点耗时与成员权限', async ({ page }) => {
  await login(page, '管理员')
  const runId = await send(page, '2026年5月订单数')
  await expect(page.getByRole('heading', { name: '分析结果' })).toBeVisible()
  await page.getByRole('link', { name: '运行控制台' }).click()
  await expect(page.getByText('执行 P95', { exact: true })).toBeVisible()
  await page.getByRole('checkbox', { name: /秒刷新/ }).uncheck()
  const prefix = page.getByRole('searchbox', { name: '搜索任务 ID 前缀' })
  await prefix.fill('不存在的任务')
  await expect(page.getByText('没有符合条件的任务')).toBeVisible()
  await prefix.fill(runId.slice(0, 12))
  const summary = page.locator('main summary.run-row')
  await expect(summary).toHaveCount(1)
  await expect(summary).toContainText(runId.slice(0, 8))
  const status = page.getByLabel('筛选任务状态')
  await status.selectOption('FAILED')
  await expect(page.getByText('没有符合条件的任务')).toBeVisible()
  await status.selectOption('SUCCEEDED')
  await summary.click()
  await expect(page.getByRole('heading', { name: '节点耗时' })).toBeVisible()
  await expect(page.locator('.trace')).toContainText('追踪 ID')
  await page.locator('.audit summary').click()
  await page.getByLabel('仅显示异常').uncheck()
  await expect(page.locator('.audit')).toContainText(runId)
  await expect(page.locator('.audit')).toContainText('提交任务')
  await expect(page.getByText('执行只读查询', { exact: true })).toBeVisible()
  await expect(page.getByText('没有外部模型调用记录')).toBeVisible()
  await expect(page.getByRole('main')).not.toContainText('2026年5月订单数')
  await page.getByRole('link', { name: '成员管理' }).click()
  await expect(page.getByRole('button', { name: '唯一管理员' })).toBeDisabled()
  await page.getByRole('button', { name: '更改角色' }).click()
  await expect(page.getByRole('dialog')).toContainText('analyst.a@demo.local')
  await page.getByRole('button', { name: '取消', exact: true }).click()
  const analyst = page.locator('.member').filter({ hasText: 'analyst.a@demo.local' })
  for (const role of ['管理员', '分析员']) {
    await analyst.getByRole('button', { name: '更改角色' }).click()
    await page.getByRole('button', { name: '确认更改' }).click()
    await expect(analyst.getByText(role, { exact: true })).toBeVisible()
  }
  await expect(page.getByRole('button', { name: '唯一管理员' })).toBeDisabled()
  await page.getByRole('button', { name: '退出登录' }).click()
  await expect(page.getByRole('heading', { name: '登录工作台' })).toBeVisible()
})

test('窄屏从导航进入字典，从字典示例回到工作台', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page)
  await page.getByRole('button', { name: '展开导航' }).click()
  const nav = page.getByRole('navigation')
  await expect(nav).toBeInViewport()
  await nav.getByRole('link', { name: '数据字典' }).click()
  await expect(page.getByRole('heading', { name: '数据字典' })).toBeVisible()
  await expect(nav).not.toBeInViewport()
  const example = '2026年4月每周销售额趋势'
  await page.getByRole('button', { name: example }).click()
  await expect(page.getByLabel('分析问题')).toHaveValue(example)
  await send(page)
  await expect(page.getByRole('img', { name: '分析图表' })).toBeInViewport()
  await expect(page.getByRole('button', { name: '发送分析' })).toBeInViewport()
})

test('无构建客户端支持检索与重新提问，管理员可筛选任务', async ({ page }) => {
  await page.goto('/local/index.html')
  await page.getByLabel('邮箱').fill('admin.a@demo.local')
  await page.getByLabel('密码').fill('e2e-only-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByLabel('分析问题')).toBeVisible()
  await expect(page.getByRole('button', { name: /新建分析/ })).toBeEnabled()
  const question = '对比2026年2月和3月华北销售件数'
  await page.getByLabel('分析问题').fill(question)
  await page.locator('#composer button').click()
  await expect(page.locator('.result')).toBeVisible()
  await expect(page.locator('.result')).toContainText('基期 2026-02')
  await page.getByText(/查询基期/).click()
  await expect(page.locator('.result details[open]')).toContainText('2026-02-01')
  await page.reload()
  await page.locator('[data-reask]').click()
  await expect(page.getByLabel('分析问题')).toHaveValue(question)
  await page.locator('#history-q').fill('华北销售件数')
  await page.locator('#search button').click()
  await expect(page.locator('[data-cid]')).toHaveCount(1)
  await page.locator('[data-page=runs]').click()
  await page.getByLabel('任务状态').selectOption('SUCCEEDED')
  await page.locator('.run-detail summary').first().click()
  await expect(page.locator('.run-detail[open]')).toContainText('执行只读查询')
  await page.locator('[data-page=members]').click()
  await expect(page.getByLabel('admin.a@demo.local 的角色')).toBeDisabled()
})

test('跨页恢复旧会话，从最新六轮向前翻页后不丢失追问', async ({ page, serverURL }) => {
  await page.goto('/')
  await page.getByLabel('邮箱').fill('analyst.b@demo.local')
  await page.getByLabel('密码', { exact: true }).fill('e2e-only-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByLabel('分析问题')).toBeVisible()
  const questions = [
    '2026年1月销售额',
    '只看华东',
    '改成2月',
    '改成3月',
    '改成4月',
    '改成5月',
    '改成6月',
  ]
  for (let i = 0; i < questions.length; i++) {
    await send(page, questions[i])
    await expect(page.locator('.result')).toHaveCount(Math.min(i + 1, 6))
    await expect(page.locator('.question').last()).toContainText(questions[i])
    await expect(page.locator('.result').last()).toContainText('2026-0' + Math.max(i, 1) + '-01')
  }
  const url = page.url()
  const headers = { Origin: serverURL }
  const me = await (await page.request.get('/api/v1/auth/me', { headers })).json()
  for (let i = 0; i < 12; i++) {
    const res = await page.request.post('/api/v1/workspaces/workspace-b/conversations', {
      headers: { ...headers, 'X-CSRF-Token': me.csrf_token },
      data: { dataset_id: 'dataset-b', title: '其他分析 ' + i },
    })
    expect(res.status()).toBe(201)
  }
  await page.getByRole('link', { name: '历史记录' }).click()
  await page.getByLabel('下一页').click()
  await page
    .getByRole('article')
    .getByRole('link', { name: /1月销售额/ })
    .click()
  await expect(page).toHaveURL(url)
  await page.reload()
  await expect(page.locator('.question').last()).toBeInViewport()
  await page.getByRole('button', { name: '加载更早消息' }).click()
  await expect(page.locator('.question')).toHaveCount(7)
  await expect(page.locator('.question').first()).toContainText(questions[0])
  await expect(page.locator('.result')).toHaveCount(7)
  await expect(page.locator('.result').last()).toContainText('华东')
})
