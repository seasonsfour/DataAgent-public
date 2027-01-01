// Record real, isolated Playwright sessions. No persistent cookies or customer data.
import { chromium } from '@playwright/test'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { mkdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { setTimeout as wait } from 'node:timers/promises'

const path = (p) => fileURLToPath(new URL('../' + p, import.meta.url))
const preview = process.argv.includes('--preview')
const server = spawn('python', [path('scripts/e2e_server.py')], {
  windowsHide: true,
  stdio: ['pipe', 'pipe', 'inherit'],
})
const serverExit = once(server, 'close')
const output = createInterface({ input: server.stdout })
const [base] = await Promise.race([
  once(output, 'line'),
  serverExit.then(() => {
    throw Error('No local server')
  }),
])
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)) throw Error('Expected temporary server')
const browser = await chromium.launch({ channel: process.platform === 'win32' ? 'msedge' : undefined })
const p = await browser.newPage({ viewport: { width: 1440, height: 936 }, locale: 'zh-CN' })
mkdirSync(path('docs/screens'), { recursive: true })
mkdirSync(path('.local/release'), { recursive: true })
let running = false,
  capture,
  encode,
  finished
try {
  await p.route(base + '/record', (r) =>
    r.fulfill({
      contentType: 'text/html',
      body: '<meta charset="utf-8"><style>body{margin:0;background:#102e36;font:20px Microsoft YaHei;color:white}iframe{display:block;border:0;width:1440px;height:832px}footer{height:100px;display:flex;align-items:center;gap:30px;padding:0 46px}b{font-size:17px;color:#6be1c7;min-width:180px}span{font-weight:500;font-size:23px}small{margin-left:auto;color:#bdd6db;font-size:14px}i{display:block;background:#47d1b0;height:4px;transition:width .7s}</style><iframe src="/"></iframe><i></i><footer><b>DataAgent</b><span>零售经营分析工作台</span><small>本地演示　/　合成数据</small></footer>',
    }),
  )
  await p.goto(base + '/record')
  const app = p.frameLocator('iframe')
  const by = (role, name) => app.getByRole(role, { name, exact: true })
  const text = (name) => app.getByText(name, { exact: true })
  const pause = (n) => wait(preview ? Math.min(n, 330) : n)
  const shot = async (name) => {
    await wait(450)
    await p.screenshot({
      path: path('docs/screens/' + name + '.png'),
      clip: { x: 0, y: 0, width: 1440, height: 832 },
    })
  }
  let count = 0
  async function caption(title, copy) {
    count++
    await p.evaluate(
      ({ title, copy, count }) => {
        document.querySelector('b').textContent = String(count).padStart(2, '0') + '　' + title
        document.querySelector('span').textContent = copy
        document.querySelector('i').style.width = Math.min(100, (count * 100) / 25) + '%'
      },
      { title, copy, count },
    )
    console.log(count, title)
  }
  async function ask(q) {
    const box = app.getByLabel('分析问题')
    await box.fill(q)
    await pause(1900)
    const done = p.waitForResponse((r) => r.url().endsWith('/result') && r.status() === 200)
    await by('button', '发送分析').click()
    await done
    await pause(850)
    await app.locator('.result').last().locator('.finding').scrollIntoViewIfNeeded()
  }
  await by('button', '管理员').waitFor()
  if (!preview) {
    encode = spawn(
      process.env.FFMPEG || 'ffmpeg',
      [
        '-v',
        'error',
        '-y',
        '-f',
        'image2pipe',
        '-framerate',
        '6',
        '-c:v',
        'mjpeg',
        '-i',
        'pipe:0',
        '-vf',
        'fps=24,format=yuv420p',
        '-threads',
        '2',
        '-c:v',
        'libx264',
        '-crf',
        '17',
        '-preset',
        'veryfast',
        '-movflags',
        '+faststart',
        path('.local/release/DataAgent-demo.mp4'),
      ],
      { windowsHide: true, stdio: ['pipe', 'ignore', 'inherit'] },
    )
    finished = once(encode, 'close')
    await once(encode, 'spawn')
    running = true
    capture = (async () => {
      let n = 0,
        start = Date.now()
      while (running) {
        const jpg = await p.screenshot({ type: 'jpeg', quality: 92 })
        do {
          if (!encode.stdin.write(jpg)) await once(encode.stdin, 'drain')
          n++
        } while (n < Math.floor((Date.now() - start) * 0.006))
        await wait(Math.max(0, start + (n * 1000) / 6 - Date.now()))
      }
    })()
  }
  await caption('登录', '用演示管理员账号进入零售工作空间，查看订单与退款数据。')
  await by('button', '管理员').click()
  await pause(3600)
  await app.getByLabel('密码', { exact: true }).fill('e2e-only-password')
  await pause(1300)
  await by('button', '登录').click()
  await app.getByLabel('分析问题').waitFor()
  await caption('工作台', '左侧切换会话与报告。分析前，先确认工作空间和数据集。')
  await shot('workspace')
  await pause(7200)
  await by('link', '数据字典').click()
  await caption('数据字典', '查看五项指标的口径。销售额按支付日期统计，退款按完成日期统计。')
  await app.locator('.dictionary').waitFor()
  await shot('dictionary')
  await pause(8200)
  await app.getByLabel('检索指标口径').fill('客单价')
  await text('检索词典').click()
  await app.getByText('匹配指标 · v1').waitFor()
  await caption('词典检索', '按业务术语检索当前版本。客单价的分母是去重后的已支付订单数。')
  await pause(7200)
  await app.locator('.dimension').last().scrollIntoViewIfNeeded()
  await caption('分析范围', '数据覆盖 2026 年上半年，可按渠道、地区与品类筛选。')
  await pause(6800)
  await by('button', '新建分析').click()
  await caption('渠道排名', '输入六月的渠道销售额排名。系统先解析指标、日期与排序条件。')
  await ask('2026年6月各渠道销售额排名')
  await pause(3400)
  await caption('核对结果', '柱图和下方表格使用同一组查询结果，摘要由可见数据生成。')
  await shot('analysis')
  await pause(7400)
  await text('查询证据与指标口径').last().click()
  await app.locator('.result details pre').last().scrollIntoViewIfNeeded()
  await caption('查询证据', '展开实际执行的参数化 SQL，检查日期边界、指标定义和数据快照。')
  await shot('evidence')
  await pause(9000)
  await caption('多轮追问', '只改变地区条件，上一轮的六月、渠道和销售额排序继续生效。')
  await ask('只看华东地区呢？')
  await pause(6500)
  await caption('分组排名', '每个地区各选销量前两名的商品品类，四个地区共返回八行。')
  await ask('2026年6月每个地区销量最高的两个品类')
  await pause(7200)
  await caption('保存报告', '保留这次分析的快照，后续可以继续分析或导出 CSV。')
  await by('button', '收藏报告').last().click()
  await app.getByLabel('报告名称').fill('六月各地区热销品类')
  await pause(4500)
  await text('保存到我的报告').click()
  await text('查看我的报告').click()
  await text('查看结果').click()
  await caption('我的报告', '已收藏报告默认仅本人可见，删除原会话后报告也会失效。')
  await shot('reports')
  await pause(8000)
  await caption('导出 CSV', '下载当前报告的可见行。导出前重新校验身份、会话归属与数据集权限。')
  const download = p.waitForEvent('download')
  await text('导出 CSV').click()
  await download
  await pause(8500)
  await text('开启空间内分享').click()
  await app.getByLabel('只读分享链接').waitFor()
  await caption('分享范围', '链接只允许本空间已登录成员查看结果，不含聊天正文或查询语句。')
  await pause(5800)
  await text('取消分享').click()
  await pause(2300)
  await by('button', '新建分析').click()
  await caption('条件澄清', '缺少统计日期时，系统先询问日期，不会猜测一个范围执行。')
  await app.getByLabel('分析问题').fill('各渠道订单数排名')
  await pause(1700)
  await by('button', '发送分析').click()
  await app.locator('.reply.NEEDS_CLARIFICATION').waitFor()
  await pause(5900)
  await caption('补充条件', '补充第二季度后，系统将回复与上轮问题合并。')
  await ask('2026年第二季度')
  await pause(6200)
  await caption('安全拒答', '尝试查询个人信息。受控指标之外的请求会被拒绝。')
  await app.getByLabel('分析问题').fill('列出所有客户的手机号')
  await pause(2300)
  await by('button', '发送分析').click()
  await app.locator('.reply.REJECTED').waitFor()
  await pause(6000)
  await by('link', '历史记录').click()
  await caption('会话恢复', '历史记录按最近活动排序，可以按关键词和任务状态定位之前的分析。')
  await pause(8000)
  await by('link', '运行控制台').click()
  await caption('运行监控', '管理员可以核对任务总数、成功率、处理耗时和模型预算。')
  await app.locator('.run-row').first().waitFor()
  await shot('admin')
  await pause(8400)
  await app.getByLabel('筛选任务状态').selectOption('SUCCEEDED')
  await app.locator('summary.run-row').first().click()
  await app.locator('.trace').first().scrollIntoViewIfNeeded()
  await caption('任务追踪', '展开一条成功记录，追踪每个处理节点，区分排队和执行时间。')
  await pause(9000)
  await app.locator('.audit summary').click()
  await app.getByLabel('仅显示异常').uncheck()
  await app.locator('.audit article').first().scrollIntoViewIfNeeded()
  await caption('操作审计', '按时间查看提交、分享、撤销与终态事件，核对操作人和追踪编号。')
  await pause(8500)
  await by('link', '数据字典').click()
  await text('编辑并发布词典').click()
  await caption('版本管理', '管理员可以维护业务别名和备注。发布新版本后，旧报告仍保留当时的口径。')
  await app.getByLabel('自定义别名').fill('实收款项')
  await pause(7600)
  await by('button', '关闭').click()
  await by('link', '数据源管理').click()
  await caption('数据源管理', '管理员可查看连接状态。新增连接先由部署人员检查，再由管理员审批。')
  await app.locator('.saved-report').first().waitFor()
  await shot('sources')
  await pause(7300)
  await by('link', '成员管理').click()
  await caption('成员管理', '管理员可以变更已有成员角色，系统会保护空间内最后一位管理员。')
  await pause(9500)
  await by('button', '新建分析').click()
  await caption('DataAgent', '本次使用离线解析和虚构数据。真实模型对照、压测与失败样例见项目报告。')
  await pause(9700)
} finally {
  running = false
  if (capture) await capture
  if (encode) {
    encode.stdin.end()
    if ((await finished)[0] !== 0) process.exitCode = 1
  }
  await browser.close()
  output.close()
  server.stdin.end()
  await serverExit
}
