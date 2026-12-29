import assert from 'node:assert/strict'
import { writeFileSync, existsSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

export async function testOutage(page, lab, origin, workspace, password) {
  const click = name => lab.getByRole('button', { name, exact: true }).click()
  const field = name => lab.locator('[name="' + name + '"]')
  const idle = () => lab.locator('body:not([aria-busy])').waitFor({ timeout: 60000 })
  const signal = name => writeFileSync(join(workspace, name), '', { flag: 'wx' })
  async function wait(name) {
    for (let i = 0; i < 600; i++) {
      if (existsSync(join(workspace, name))) return
      await delay(200)
    }
    throw Error('No network confirmation')
  }
  await field('username').fill('alice')
  await field('password').fill(password)
  await click('登录')
  await idle()
  await click('论文送审')
  await click('新稿送审')
  await field('title').fill('合成断线演练')
  await field('url').fill('https://www.overleaf.com/project/' + '0'.repeat(24))
  await field('mentor').selectOption('mentor')
  await field('label').fill('synthetic1')
  await field('question').fill('复核合成标签')
  await field('invited').check()
  let attempts = 0
  page.on('request', req => { if (req.method() === 'POST' && req.url().endsWith('/reviews')) attempts++ })
  await page.route(origin + '/api/projects/lab/reviews', async route => {
    const response = await route.fetch({ maxRedirects: 0 })
    assert.equal(response.status(), 200)
    signal('accepted')
    await wait('down')
    await route.abort()
  }, { times: 1 })
  await click('提交送审')
  await wait('down')
  await idle()
  await lab.getByText(/操作未确认完成/).waitFor()
  assert.equal(await lab.locator('dialog > *,article').count(), 0)
  await Promise.all([page.waitForResponse(r => r.url() === origin+'/api/me' && r.status()===502, {timeout:60000}), click('重新验证')])
  await idle()
  await lab.getByText(/操作未确认完成/).waitFor()
  signal('offline-verified')
  await wait('up')
  await Promise.all([page.waitForResponse(r => r.url() === origin+'/api/me' && r.status()===200), click('重新验证')])
  await idle()
  await lab.getByText('已核实，上一次操作已完成。').waitFor()
  assert.equal(await lab.locator('article').count(), 1)
  assert.equal(attempts, 1)
  await click('退出登录')
  await lab.locator('#login').waitFor()
  console.log('PASS authenticated DSH, offline 502, rechecked identity and one recorded review')
}
