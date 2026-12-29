// Use a fresh loopback-only "uv run python -m ember demo --test --port 8766" for each run.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync } from 'node:fs'
import path from 'node:path'

const base = new URL(process.env.EMBER_TEST_ORIGIN || 'http://127.0.0.1:8766')
assert.equal(base.hostname, '127.0.0.1', 'Only use the disposable loopback fixture')
const out = path.resolve('.tmp/panel')
mkdirSync(out, { recursive: true })
process.env.TEMP = process.env.TMP = process.env.TMPDIR = out
const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH || (existsSync(chrome) ? chrome : undefined),
  headless: true, args: ['--disable-background-networking', '--disable-sync', '--no-first-run'],
})
const errors = []
const button = (p, name) => p.getByRole('button', { name, exact: true })
const click = (p, name) => button(p, name).click()
const confirm = (p, name) => click(p.locator('dialog'), name)
const field = (p, name) => p.locator('dialog [name=' + name + ']')
const fill = (p, name, text) => field(p, name).fill(text)
const has = (p, text) => p.getByText(text, { exact: true }).first().waitFor()
const idle = p => p.locator('body:not([aria-busy])').waitFor()

async function shot(p, name) {
  await idle(p)
  assert.equal(await p.getByText('Invalid Date').count(), 0)
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'horizontal overflow')
  await p.screenshot({ path: path.join(out, name + '.png'), fullPage: true })
}

async function login(user, width = 1120) {
  const ctx = await browser.newContext({ viewport: { width, height: 760 }, locale: 'zh-CN', serviceWorkers: 'block' })
  await ctx.route('**/*', route => {
    if (new URL(route.request().url()).origin === base.origin) return route.continue()
    errors.push('unexpected origin')
    return route.abort()
  })
  const p = await ctx.newPage()
  p.setDefaultTimeout(6500)
  p.on('pageerror', err => errors.push(err.message))
  p.on('response', res => { if (res.status() >= 500) errors.push('server error ' + res.status()) })
  await p.goto(base.origin)
  if (user === 'alice') await shot(p, 'login')
  return signIn(p, user)
}

async function signIn(p, user) {
  await p.locator('[name=username]').fill(user)
  await p.locator('[name=password]').fill('Test-pass-1234')
  await click(p, '登录')
  await idle(p)
  return p
}

// All administrative changes target synthetic accounts on the throwaway demo instance.
async function disableTestAccount() {
  const login = await fetch(base.origin + '/api/login', {
    method: 'POST', redirect: 'error', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: 'admin', password: 'Test-pass-1234' }),
  })
  assert.equal(login.status, 200)
  const headers = { Authorization: 'Bearer ' + (await login.json()).token, 'Content-Type': 'application/json' }
  try {
    const response = await fetch(base.origin + '/api/admin/members/other/disable', {
      headers, method: 'POST', redirect: 'error',
    })
    assert.equal(response.status, 200)
  } finally {
    await fetch(base.origin + '/api/logout', { headers, method: 'POST', redirect: 'error' })
  }
}

async function assertClear(page) {
  await idle(page)
  const screen = await page.locator('body').textContent()
  assert.doesNotMatch(screen, /rain\.csv|station,rain_mm|测站降雨样例|缺测值清洗|降雨估计实验的缺测值处理/)
  assert.equal(await page.locator('dialog > *').count(), 0)
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0)
}

async function addOther(mentor) {
  await click(mentor, '项目成员')
  const owner = mentor.locator('dialog .grant').filter({ hasText: '指导老师' })
  await owner.waitFor()
  assert.equal(await owner.locator('button').count(), 0)
  assert.equal(await mentor.locator('dialog').getByText('对照成员').count(), 0)
  await click(mentor, '添加成员')
  await field(mentor, 'maintenance').check()
  assert.equal(await mentor.locator('#extra-roles').isVisible(), false)
  await field(mentor, 'maintenance').uncheck()
  await fill(mentor, 'member', 'other')
  await click(mentor, '核对内容')
  await confirm(mentor, '确认添加')
  await idle(mentor)
  await click(mentor.locator('.grant').filter({ hasText: 'other' }), '授予读取')
  await mentor.locator('dialog input').check()
  await confirm(mentor, '确认授权')
  await idle(mentor)
}

async function isolation(mentor) {
  await click(mentor, '数据授权')
  await addOther(mentor)
  await click(mentor, '项目成员')
  const other = mentor.locator('dialog .grant').filter({ hasText: '对照成员' })
  await click(other, '调整角色')
  await mentor.locator('dialog input[value=reviewer]').check()
  await click(mentor, '核对内容')
  await confirm(mentor, '确认修改')
  await click(mentor, '项目成员')
  await other.getByText('项目成员、审核人').waitFor()
  await shot(mentor, 'members')
  await click(other, '移除')
  await field(mentor, 'checked').check()
  await confirm(mentor, '确认移除')
  await idle(mentor)
  assert.equal(await mentor.locator('.grant').filter({ hasText: 'other' }).count(), 0)
  await addOther(mentor)
  console.log('PASS project membership, owner protection, role change, removal and fresh grant')
  const p = await login('other', 720)
  const project = p.locator('#project')
  assert.equal(await project.inputValue(), 'control')
  await assertClear(p)
  await project.selectOption('lab')
  await has(p, 'rain.csv')
  await click(p, '预览')
  await p.locator('pre').waitFor()
  await p.context().setOffline(true)
  await has(p, '重新验证')
  await assertClear(p)
  await shot(p, 'offline')
  await p.context().setOffline(false)
  await click(p, '重新验证')
  await has(p, 'rain.csv')
  await project.selectOption('control')
  await has(p, '暂无可读取的数据')
  await assertClear(p)
  await project.selectOption('lab')
  await has(p, 'rain.csv')
  await click(p, '预览')
  await p.locator('pre').waitFor()
  await disableTestAccount()
  await confirm(p, '下载文件')
  await has(p, '登录科研服务')
  await assertClear(p)
  await signIn(p, 'other')
  await has(p, '账号或密码无效')
  await signIn(p, 'admin')
  await has(p, '没有可访问的项目')
  await assertClear(p)
  console.log('PASS project switch, offline preview, disabled account 401, old session, relogin as admin')
}

async function grant(mentor, read) {
  await click(mentor, '数据授权')
  const row = mentor.locator('.grant').filter({ hasText: 'bob' })
  await click(row, read ? '授予读取' : '撤销授权')
  await mentor.locator('dialog input').check()
  await confirm(mentor, read ? '确认授权' : '确认撤销')
  await idle(mentor)
}

async function checkAssistant(member) {
  await click(member, '连接助手')
  await field(member, 'checked').check()
  await confirm(member, '签发个人令牌')
  const endpoint = await member.locator('dialog #endpoint').inputValue()
  assert.equal(endpoint, base.origin + '/mcp/lab')
  const token = await member.locator('dialog #token').inputValue()
  const call = (name, args = {}) => fetch(endpoint, {
    method: 'POST', redirect: 'error',
    headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } }),
  })
  await member.locator('dialog footer button').click()
  assert.equal(await member.locator('#token').count(), 0)
  const list = await (await call('list_datasets')).json()
  const dataset = JSON.parse(list.result.content[0].text)[0]
  assert.equal((await call('read_dataset_file', { file_id: dataset.files[0].id })).status, 200)
  await click(member, '分享成果')
  assert.ok(await field(member, 'sources').isChecked())
  await click(member, '取消')
  await click(member, '开始新实验')
  await click(member, '分享成果')
  assert.equal(await field(member, 'sources').isChecked(), false)
  await click(member, '取消')
  await click(member, '连接助手')
  await click(member, '吊销本会话令牌')
  await idle(member)
  assert.equal((await call('list_datasets')).status, 401)
  console.log('PASS MCP issuance, read, source prefill, reset, revocation')
}

async function share(alice) {
  await click(alice, '预览')
  await alice.locator('pre').getByText('rain_mm', { exact: false }).waitFor()
  await alice.locator('dialog footer button').first().click()
  await click(alice, '分享成果')
  assert.ok(await field(alice, 'sources').isChecked())
  await alice.locator('dialog input[value=bob]').check()
  await fill(alice, 'notes', '复算时用 -999 标记缺测值')
  await fill(alice, 'code', 'r1')
  await fill(alice, 'parameters', 'seed=42')
  await fill(alice, 'skills', '无')
  await field(alice, 'files').setInputFiles({ name: 'out.csv', mimeType: 'text/csv', buffer: Buffer.from('result,7') })
  await click(alice, '核对内容')
}

async function publish(mentor, tab) {
  await click(mentor, tab)
  await click(mentor, '核对并发布')
  await mentor.locator('dialog input').check()
  await confirm(mentor, '审核通过')
  await has(mentor, '已发布')
}

try {
  const a = await login('alice')
  await has(a, 'rain.csv')
  await shot(a, 'data')
  await checkAssistant(a)
  const ev = await a.locator('article .mono').innerText()
  const m = await login('mentor', 900)
  const b = await login('bob', 390)
  await has(b, '暂无可读取的数据')
  let reservations = 0
  a.on('request', req => {
    if (req.method() === 'POST' && req.url().endsWith('/snapshots')) reservations++
  })
  await share(a)
  await shot(a, 'confirm')
  await click(a, '返回修改')
  await field(a, 'sources').uncheck()
  await click(a, '核对内容')
  await has(a, '请勾选来源版本和接收人。')
  await click(a, '取消')
  assert.equal(reservations, 0)
  await share(a)
  const denied = a.waitForResponse(res => res.url().endsWith('/snapshots') && res.status() === 403)
  await click(a, '确认并上传')
  await denied
  await idle(a)
  await grant(m, true)
  await share(a)
  await a.route('**/lab/snapshots', async route => {
    assert.ok((await route.fetch({ maxRedirects: 0 })).ok())
    await route.abort()
  }, { times: 1 })
  await click(a, '确认并上传')
  await has(a, '重新验证')
  await click(a, '重新验证')
  await has(a, '上传尚未完成')
  await click(a, '继续上传并发布')
  await has(a, 'out.csv')
  assert.equal(reservations, 2)
  await shot(a, 'snapshot')
  await click(b, '成果快照')
  await has(b, 'out.csv')
  await shot(b, 'bob')
  console.log('PASS prefill, cancel, denied reservation, grant, snapshot')

  await click(a, '据此起草知识')
  assert.match(await field(a, 'evidence').inputValue(), /^EV-[A-F0-9]{16}$/)
  assert.equal(await field(a, 'body').inputValue(), '')
  assert.equal(await field(a, 'title').inputValue(), '')
  await click(a, '取消')
  await click(a, '数据目录')
  await click(a, '据此起草知识')
  assert.equal(await field(a, 'evidence').inputValue(), ev)
  await fill(a, 'title', '缺测值清洗')
  await fill(a, 'body', '<img src=x onerror=alert(1)>')
  await fill(a, 'evidence', ev)
  await click(a, '核对内容')
  await click(a, '提交审核')
  await has(a, '待审核')
  assert.equal(await a.locator('img').count(), 0)
  await publish(m, '实验知识')
  await click(b, '实验知识')
  await click(b, ev)
  await has(b, 'rain.csv')
  await grant(m, false)
  await click(b, '预览')
  await has(b, '文件不可用')
  assert.equal(await b.getByText('rain.csv').count(), 0)
  await click(b, ev)
  await has(b, '证据不可用')
  await has(b, '缺测值清洗')
  console.log('PASS knowledge, untrusted text, revoked evidence and stale preview clearing')

  await click(a, '科研 Skill')
  await click(a, '提交 Skill')
  await fill(a, 'title', '清洗工具')
  await fill(a, 'body', '使用本地文件清洗')
  await field(a, 'files').setInputFiles(['SKILL.md', 'sample.csv', 'clean.py'].map(name => path.join('examples/rainfall-clean', name)))
  await click(a, '核对内容')
  await click(a, '提交审核')
  await has(a, '待审核')
  await publish(m, '科研 Skill')
  await click(b, '科研 Skill')
  await click(b, '检查并下载')
  await b.locator('dialog input').check()
  const dl = b.waitForEvent('download')
  await click(b, '下载此版本')
  assert.ok((await dl).suggestedFilename().endsWith('.zip'))
  await click(a, '协作交接')
  await click(a, '新建交接')
  await fill(a, 'title', '核对清洗方法')
  await fill(a, 'body', '检查缺测值处理')
  await field(a, 'assignee').selectOption('bob')
  await confirm(a, '新建交接')
  await has(a, '待处理')
  await click(b, '协作交接')
  await click(b, '完成')
  await fill(b, 'body', '复核一致')
  await confirm(b, '完成')
  await has(b, '已完成')
  console.log('PASS Skill download and handover')

  await click(a, '论文送审')
  await click(a, '新稿送审')
  await fill(a, 'title', '降雨估计实验的缺测值处理')
  await fill(a, 'url', 'https://www.overleaf.com/read/invalid-public-link')
  await field(a, 'mentor').selectOption('mentor')
  await fill(a, 'label', 'draft1')
  await fill(a, 'question', '是否接受缺测值清洗方法？')
  await field(a, 'invited').check()
  const invalid = a.waitForResponse(res => res.url().endsWith('/reviews') && res.status() === 422)
  await click(a, '提交送审')
  await invalid
  await a.locator('dialog #warning').waitFor()
  await fill(a, 'url', 'https://www.overleaf.com/project/' + 'a'.repeat(24))
  // Lose the response after a successful write. The panel must check the request ID before retrying.
  await a.route('**/reviews', async route => {
    await route.fetch()
    await route.abort()
  }, { times: 1 })
  await click(a, '提交送审')
  await click(a, '重新验证')
  await has(a, '已核实，上一次操作已完成。')
  assert.equal(await a.locator('article').count(), 1)
  await click(b, '论文送审')
  await has(b, '暂无送审记录')
  await click(m, '论文送审')
  await has(m, '降雨估计实验的缺测值处理')
  await shot(m, 'review')
  await click(m, '返还')
  await fill(m, 'result_label', 'back1')
  await fill(m, 'comment', '请补充依据')
  await field(m, 'checked').check()
  await confirm(m, '返还')
  await has(m, '已返还')
  await click(a, '刷新')
  await click(a, '再次送审')
  await fill(a, 'label', 'draft2')
  await fill(a, 'question', '请确认终稿')
  await field(a, 'invited').check()
  await click(a, '提交送审')
  await has(a, '待审')
  await click(a, '撤回送审')
  await confirm(a, '撤回送审')
  await has(a, '已撤回')
  await a.context().setOffline(true)
  await has(a, '重新验证')
  await a.context().setOffline(false)
  await click(a, '重新验证')
  await has(a, '已撤回')
  await click(a, '退出登录')
  await has(a, '登录科研服务')
  await assertClear(a)
  await signIn(a, 'bob')
  await click(a, '论文送审')
  await has(a, '暂无送审记录')
  await assertClear(a)
  await isolation(m)
  assert.deepEqual(errors, [])
  console.log('PASS private review, lost response, reconnect, logout and unrelated admin')
} finally {
  await browser.close()
}
