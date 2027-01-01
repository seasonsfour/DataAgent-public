import { test as base, expect, type Page } from '@playwright/test'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

const script = fileURLToPath(new URL('../../scripts/e2e_server.py', import.meta.url))

export const test = base.extend<{}, { serverURL: string }>({
  serverURL: [
    async ({}, use) => {
      const child = spawn('python', [script], { stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true })
      const output = createInterface({ input: child.stdout })
      const closed = once(child, 'close')
      try {
        const [url] = await Promise.race([
          once(output, 'line'),
          closed.then(([code]) => {
            throw new Error('Test server exited before startup (' + code + ')')
          }),
        ])
        if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(url)) throw new Error('Invalid test server URL')
        await use(url)
      } finally {
        output.close()
        child.stdin.end()
        const [code] = await closed
        if (code !== 0) throw new Error('Test server exited with code ' + code)
      }
    },
    { scope: 'worker', timeout: 90_000 },
  ],
  baseURL: async ({ serverURL }, use) => use(serverURL),
})

export async function login(page: Page, role: '分析员' | '管理员' = '分析员') {
  await page.goto('/')
  await page.getByRole('button', { name: role, exact: true }).click()
  await page.getByLabel('密码', { exact: true }).fill('e2e-only-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByLabel('分析问题')).toBeVisible()
}

export async function send(page: Page, question?: string) {
  if (question) await page.getByLabel('分析问题').fill(question)
  const submission = page.waitForResponse(
    (response) => response.request().method() === 'POST' && response.url().endsWith('/runs'),
  )
  await page.getByRole('button', { name: '发送分析' }).click()
  const response = await submission
  expect(response.status()).toBe(202)
  return (await response.json()).run_id as string
}
