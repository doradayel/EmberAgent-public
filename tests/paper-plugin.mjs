// Only called via tools.verify_paper_plugin on a disposable loopback fixture.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, realpathSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { chromium } from 'playwright'

let input = ''
for await (const chunk of process.stdin) input += chunk
const { address, origin, workspace, passwords, archive } = JSON.parse(input)
const parent = new URL(address).origin
for (const host of [origin, parent]) {
  assert.match(host, /^http:\/\/127\.0\.0\.1:\d+$/)
  assert.notEqual(new URL(host).port, '18765')
}
assert.equal(path.dirname(realpathSync(workspace)), realpathSync('.tmp'))
const local = path.join(workspace, 'private-fixture.csv')
const original = Buffer.from('id,value\nlocal-only-sentinel,1\nb,2\nc,3\nd,4\n')
writeFileSync(local, original)
const click = (ui, name) => ui.getByRole('button', { name, exact: true }).click()
const idle = ui => ui.locator('body:not([aria-busy])').waitFor({ timeout: 180000 })
const visible = (ui, text) => ui.getByText(text, { exact: true }).first().waitFor()
const errors = []
let stage = 'launch'
let browser

async function embedded(page) {
  const tab = page.getByText('课题组', { exact: true }).first()
  await tab.waitFor()
  const welcome = page.getByRole('button', { name: '继续', exact: true })
  if (await welcome.waitFor({ timeout: 2000 }).then(() => true, () => false)) await welcome.click()
  const setup = page.getByText('添加 API Key', { exact: true }).first()
  if (await setup.waitFor({ timeout: 2000 }).then(() => true, () => false)) await page.keyboard.press('Escape')
  await tab.click()
  const frame = page.frameLocator('iframe[title="课题组"]')
  assert.equal(await frame.locator('meta[name=ember-dsh]').getAttribute('content'), parent)
  return frame
}

try {
  browser = await chromium.launch({ channel: 'chrome', headless: true,
    args: ['--disable-background-networking', '--disable-sync', '--disable-component-update', '--no-first-run'] })
  const context = await browser.newContext({ viewport: { width: 1440, height: 920 },
    locale: 'zh-CN', serviceWorkers: 'block' })
  await context.route('**/*', route => {
    if ([origin, parent].includes(new URL(route.request().url()).origin)) return route.continue()
    errors.push('unexpected external request')
    return route.abort()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(18000)
  page.on('pageerror', () => errors.push('browser error'))
  let transferred = 0
  page.on('request', req => {
    if (req.url().startsWith(origin + '/_local/lab/upload/')) transferred++
  })
  stage = 'initial login'
  await page.goto(address, { waitUntil: 'domcontentloaded' })
  const lab = archive ? page : await embedded(page)
  const dialog = lab.locator('dialog')
  const field = name => dialog.locator('[name="' + name + '"]')
  const close = () => dialog.getByRole('button', { name: '关闭', exact: true }).first().click()
  const jobs = lab.locator('#plugin-jobs article')
  const latest = jobs.first()
  const go = async name => { await click(lab, name); await idle(lab) }
  const submit = async name => { await click(dialog, name); await idle(lab) }
  async function login(user) {
    const form = lab.locator('#login')
    assert.equal(await form.evaluate(el => el.ownerDocument.location.origin), origin)
    await form.locator('[name=username]').fill(user)
    await form.locator('[name=password]').fill(passwords[user])
    await go('登录')
    assert.equal(await lab.locator('#project').inputValue(), 'lab')
  }
  async function start(count) {
    await submit('确认并在本机运行')
    await jobs.nth(count - 1).waitFor()
  }
  await login('alice')
  if (archive) {
    stage = 'review without engine'
    await go('论文送审')
    assert.equal(await lab.getByText('本机核对', { exact: true }).count(), 0)
    await go('新稿送审')
    await field('title').fill('合成送审示例')
    await field('url').fill('https://www.overleaf.com/project/000000000000000000000000')
    await field('mentor').selectOption('mentor')
    await field('label').fill('sample-v1')
    await field('question').fill('请核对模拟标签。')
    await field('invited').check()
    await submit('提交送审')
    await visible(lab, '待审')
    stage = 'browser ZIP installation'
    await go('科研工具')
    await go('安装引擎')
    await field('zip').setInputFiles(archive)
    await submit('核对内容')
    await submit('确认安装')
    await visible(lab, '已启用')
    console.log('PASS normal author review without engine and browser ZIP installation')
  }
  stage = 'local CSV and generated manifest'
  await go('论文送审')
  await go('本机核对')
  await field('files').setInputFiles(local)
  await field('label').fill('sample-v1')
  await dialog.locator('summary').filter({ hasText: '填写核对清单' }).click()
  await click(dialog, '添加核对项')
  await field('tableFile').selectOption('private-fixture.csv')
  await field('range').fill('B2:B5')
  await field('mean').fill('3.50')
  await submit('核对内容')
  await visible(dialog, '核对清单.csv')
  assert.equal(transferred, 0)
  await start(1)
  assert.equal(transferred, 2)
  await visible(latest, '运行结束')
  await click(latest, '查看摘要')
  await visible(dialog, '均值不一致')
  assert.match(await dialog.innerText(), /3\.50.*2\.5/)
  assert.equal(await dialog.getByText('分享核对摘要', { exact: true }).count(), 0)
  await close()
  stage = 'report download and re-import'
  for (const kind of ['HTML', 'JSON']) {
    const [download] = await Promise.all([page.waitForEvent('download'), click(latest, '下载 ' + kind)])
    const data = readFileSync(await download.path())
    if (kind === 'HTML') {
      assert.match(data.toString(), /均值不一致/)
    } else {
      const report = JSON.parse(data)
      assert.equal(report.files[0].sha256, createHash('sha256').update(original).digest('hex'))
      assert.equal(report.checks[0].actual.mean, 2.5)
      assert.equal(report.checks[0].reported.mean, '3.50')
      await go('导入核对报告')
      await field('report').setInputFiles({ name: 'local.json', mimeType: 'application/json', buffer: data })
      await submit('查看报告')
      await visible(dialog, '均值不一致')
      await close()
    }
  }
  stage = 'cancel a second run'
  await go('本机核对')
  await field('files').setInputFiles(local)
  await submit('核对内容')
  await start(2)
  await click(latest, '取消任务')
  await visible(latest, '已取消')
  assert.equal(await latest.locator('[data-action=download]').count(), 0)
  stage = 'authorized version and sharing preview'
  await go('数据目录')
  await go('本机核对')
  assert.ok(await field('remote').isChecked())
  await field('files').setInputFiles(local)
  await field('label').fill('sample-v1')
  await submit('核对内容')
  assert.match(await lab.locator('#preview').innerText(), /rain\.csv/)
  await start(3)
  await visible(latest, '运行结束')
  await click(latest, '查看摘要')
  await submit('分享核对摘要')
  await field('mentor').selectOption('mentor')
  assert.equal(await field('label').inputValue(), 'sample-v1')
  assert.equal(await field('label').isEditable(), false)
  await field('notes').fill('本次仅核对合成样本。')
  await field('checked').check()
  await submit('核对内容')
  const preview = await lab.locator('#preview').innerText()
  assert.match(preview, /check-summary\.txt/)
  assert.match(preview, /测站降雨样例 · v3/)
  assert.doesNotMatch(preview, /rain\.csv|private-fixture|local-only-sentinel/)
  await submit('取消')
  if (archive) {
    stage = 'mentor permissions and exact snapshot'
    const mentor = await context.newPage()
    mentor.setDefaultTimeout(12000)
    await mentor.goto(origin)
    await mentor.locator('#login [name=username]').fill('mentor')
    await mentor.locator('#login [name=password]').fill(passwords.mentor)
    const visit = async name => { await click(mentor, name); await idle(mentor) }
    await visit('登录')
    const grant = async read => {
      await visit('数据授权')
      await click(mentor.locator('.grant').filter({ hasText: 'mentor' }), read ? '授予读取' : '撤销授权')
      await mentor.locator('dialog input').check()
      await click(mentor.locator('dialog'), read ? '确认授权' : '确认撤销')
      await idle(mentor)
    }
    async function share() {
      await click(latest, '查看摘要')
      await submit('分享核对摘要')
      await field('mentor').selectOption('mentor')
      await field('notes').fill('本次仅核对合成样本。')
      await field('checked').check()
      await submit('核对内容')
      const content = await dialog.locator('#preview pre').textContent()
      assert.doesNotMatch(content, /rain\.csv|private-fixture|local-only-sentinel/)
      await submit('确认并上传')
      return content
    }
    const denied = page.waitForResponse(r => r.url().endsWith('/snapshots') && r.status() === 403)
    await share()
    await denied
    await grant(true)
    const exact = await share()
    await visible(lab, 'check-summary.txt')
    const code = await lab.locator('article .mono').innerText()
    assert.match(code, /^EV-[0-9A-F]{16}$/)
    stage = 'review version mismatch and evidence'
    await go('论文送审')
    await go('新稿送审')
    await field('title').fill('含证据的合成送审示例')
    await field('url').fill('https://www.overleaf.com/project/111111111111111111111111')
    await field('mentor').selectOption('mentor')
    await field('label').fill('wrong-version')
    await field('question').fill('请核对摘要。')
    await field('evidence').fill(code)
    await field('invited').check()
    await submit('提交送审')
    await visible(dialog, '快照的送审标签与本轮不一致，请核对稿件版本。')
    await field('label').fill('sample-v1')
    await submit('提交送审')
    await visible(lab, '查看复核证据')
    await visit('论文送审')
    await visit('查看复核证据')
    await visit('预览')
    assert.equal(await mentor.locator('dialog pre').textContent(), exact)
    await click(mentor.locator('dialog'), '取消')
    await grant(false)
    await visit('论文送审')
    await visit('查看复核证据')
    await visible(mentor, '证据不可用')
    assert.equal(await mentor.getByText('check-summary.txt').count(), 0)
    await visit('退出登录')
    await mentor.close()
    await go('科研工具')
    console.log('PASS denied sharing, exact preview, review tag, mentor access and revocation')
  }
  stage = 'disable, re-enable and isolate scopes'
  await go('停用')
  await visible(lab, '已停用')
  assert.equal(await jobs.count(), 3)
  await go('启用')
  await lab.locator('#project').selectOption('second')
  await idle(lab)
  await go('科研工具')
  await visible(lab, '已停用')
  assert.equal(await jobs.count(), 0)
  await go('退出登录')
  await login('bob')
  await go('科研工具')
  await visible(lab, '已停用')
  assert.equal(await jobs.count(), 0)
  await go('退出登录')
  assert.ok(readFileSync(local).equals(original))
  assert.deepEqual(errors, [])
  console.log('PASS', archive ? 'Panel' : 'DSH Web', 'CSV, manifest, report, cancel, source, sharing preview and isolation')
} catch (error) {
  console.error('FAIL', stage, error.name, error.stack?.match(/paper-plugin\.mjs:\d+:\d+/g))
  process.exitCode = 1
} finally {
  await browser?.close()
}
