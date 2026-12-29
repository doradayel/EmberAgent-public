// Read the one-use Web URL from a private pipe. No URLs, tokens, traces or form contents in reports.
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { verifyFlow } from './dsh-flow.mjs'

let input = ''
for await (const chunk of process.stdin) input += chunk
const { address, origin, workspace, password, outage } = JSON.parse(input)
const parent = new URL(address).origin
for (const host of [parent, origin]) assert.match(host, /^http:\/\/127\.0\.0\.1:\d+$/)
let browser
let stage = 'browser'
try {
  browser = await chromium.launch({ channel: 'chrome', headless: true,
    args: ['--disable-background-networking', '--disable-sync', '--disable-component-update', '--no-first-run'] })
  const context = await browser.newContext({ viewport: { width: 1400, height: 895 },
    locale: 'zh-CN', serviceWorkers: 'block' })
  const blocked = []
  await context.route('**/*', route => {
    if ([parent, origin].includes(new URL(route.request().url()).origin)) return route.continue()
    blocked.push(true)
    return route.abort()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(14000)
  stage = 'DSH Web'
  await page.goto(address, { waitUntil: 'domcontentloaded' })
  const panel = page.getByText('课题组', { exact: true }).first()
  await panel.waitFor()
  const welcome = page.getByRole('button', { name: '继续', exact: true })
  if (await welcome.waitFor({ timeout: 2000 }).then(() => true, () => false)) await welcome.click()
  const setup = page.getByText('添加 API Key', { exact: true }).first()
  if (await setup.waitFor({ timeout: 1800 }).then(() => true, () => false)) await page.keyboard.press('Escape')
  await panel.click()
  stage = 'embedded login'
  const lab = page.frameLocator('iframe[title="课题组"]')
  await lab.locator('#login').waitFor()
  assert.equal(await lab.locator('meta[name=ember-dsh]').getAttribute('content'), parent)
  assert.equal(await page.getByText('无法创建默认工作区', { exact: false }).count(), 0)
  if (outage) {
    stage = 'VPN interruption'
    const { testOutage } = await import('./field-outage.mjs')
    await testOutage(page, lab, origin, workspace, password)
  } else if (password) {
    stage = 'disposable flow'
    await verifyFlow({ page, lab, browser, origin, workspace, password })
  } else {
    stage = 'campus marker'
    await lab.getByText(/校内模拟环境/).waitFor()
    console.log('PASS Windows DSH Web, embedded campus login, no credentials submitted')
  }
  assert.equal(blocked.length, 0)
} catch (error) {
  const location = error.stack?.match(/dsh-(?:personal|flow|outage)\.mjs:\d+:\d+/g)
  console.error('FAIL', stage, error.name, location)
  process.exitCode = 1
} finally {
  await browser?.close()
}
