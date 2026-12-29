// Call only for a fresh disposable demo. No CLI target, saved session or credential file.
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, realpathSync, writeFileSync } from 'node:fs'
import path from 'node:path'

const click = (ui, name) => ui.getByRole('button', { name, exact: true }).click()
const dialog = ui => ui.locator('dialog')
const field = (ui, name) => dialog(ui).locator(`[name="${name}"]`)
const idle = ui => ui.locator('body:not([aria-busy])').waitFor({ timeout: 60000 })
const visible = (ui, text) => ui.getByText(text, { exact: true }).first().waitFor()

async function connect(lab, count) {
  await click(lab, '连接助手')
  await field(lab, 'checked').check()
  await click(dialog(lab), '确认连接')
  await idle(lab)
  await lab.locator('#assistant-status').filter({ hasText: `已连接 · 可见 ${count} 个版本` }).waitFor()
  assert.equal(await lab.locator('#token').count(), 0)
}

async function grant(mentor, read) {
  await click(mentor, '数据授权')
  const row = mentor.locator('.grant').filter({ hasText: 'bob' })
  await click(row, read ? '授予读取' : '撤销授权')
  await field(mentor, 'checked').check()
  await click(dialog(mentor), read ? '确认授权' : '确认撤销')
  await idle(mentor)
  await visible(row, read ? '可读取' : '未授权')
}

function within(root, target) {
  const relative = path.relative(realpathSync(root), realpathSync(target))
  assert.ok(relative && !relative.startsWith('..') && !path.isAbsolute(relative))
}

async function calculate(page, lab, workspace) {
  await click(lab, '在本机复算')
  await idle(lab)
  await visible(lab, '本机复算完成')
  assert.match(await lab.locator('#result-summary').innerText(), /4.*1.*2\.0/)
  const directory = (await lab.locator('#result-directory').innerText()).trim()
  within(workspace, directory)
  assert.deepEqual(readdirSync(directory).sort(), ['rain.csv', 'result.csv'])
  const source = path.join(directory, 'rain.csv')
  const result = path.join(directory, 'result.csv')
  within(directory, result)
  within(directory, source)
  assert.equal(readFileSync(source, 'utf8'), 'station,rain_mm\nA,2.3\nB,0.1\nC,-999\nD,1.4\nE,4.2\n')
  assert.equal(readFileSync(result, 'utf8').replaceAll('\r\n', '\n'),
    'valid_stations,missing_stations,mean_mm,max_mm\n4,1,2.0,4.2\n')
  const [plot] = await Promise.all([page.waitForEvent('download'), click(dialog(lab), '另存统计图')])
  const chart = path.join(directory, 'station-summary.png')
  await plot.saveAs(chart)
  assert.equal(readFileSync(chart).subarray(1, 4).toString(), 'PNG')
  await click(dialog(lab), '选择分享文件')
  assert.equal(await lab.locator('#result-path').inputValue(), result)
  assert.equal(await field(lab, 'code').inputValue(), 'examples/stations.py')
  assert.equal(await field(lab, 'parameters').inputValue(), 'missing=-999')
  return [result, chart]
}

async function preview(lab, result) {
  // No preview/download via REST before this point. Only the MCP read can prefill v3.
  await field(lab, 'sources').waitFor()
  assert.ok(await field(lab, 'sources').isChecked())
  await dialog(lab).locator('[name=recipients][value=bob]').check()
  await field(lab, 'notes').fill('剔除缺测值后复算测站均值')
  await field(lab, 'code').fill('examples/stations.py')
  await field(lab, 'parameters').fill('missing=-999')
  await field(lab, 'skills').fill('无')
  await field(lab, 'files').setInputFiles(result)
  await click(dialog(lab), '核对内容')
  const panel = lab.locator('#preview')
  await panel.waitFor()
  await visible(panel, '仅向 学生乙 分享')
  const text = await panel.innerText()
  assert.match(text, /测站降雨样例 · v3/)
  assert.match(text, /result\.csv/)
  assert.match(text, /station-summary\.png/)
  assert.doesNotMatch(text, /rain\.csv|指导老师/)
}

async function checkCopy(bob, mentor, [result, chart], api) {
  const original = readFileSync(result)
  writeFileSync(result, 'changed locally')
  try {
    await click(bob, '成果快照')
    await visible(bob, 'result.csv')
    await visible(bob, '剔除缺测值后复算测站均值')
    assert.equal(await bob.locator('article .file').count(), 2)
    const graph = bob.locator('article .file').filter({ hasText: 'station-summary.png' })
    const [png] = await Promise.all([bob.waitForEvent('download'), click(graph, '下载')])
    assert.ok(readFileSync(chart).equals(readFileSync(await png.path())))
    const table = bob.locator('article .file').filter({ hasText: 'result.csv' })
    const [download] = await Promise.all([bob.waitForEvent('download'), click(table, '下载')])
    assert.ok(original.equals(readFileSync(await download.path())))
    await click(table, '预览')
    await bob.locator('dialog pre').filter({ hasText: '4,1,2.0,4.2' }).waitFor()
  } finally {
    writeFileSync(result, original)
  }
  await grant(mentor, false)
  await Promise.all([
    bob.waitForResponse(r => r.url().startsWith(api + '/files/') && r.status() === 403),
    click(dialog(bob), '下载文件'),
  ])
  await idle(bob)
  await visible(bob, '还没有快照')
  assert.equal(await bob.locator('dialog > *').count(), 0)
  assert.equal(await bob.getByText('result.csv').count(), 0)
}

export async function verifyFlow({ page, lab, browser, origin, workspace, password }) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
  assert.notEqual(new URL(origin).port, '18765')
  within('.tmp', workspace)
  const api = origin + '/api/projects/lab'
  const contexts = []
  async function login(user, ui = lab) {
    const input = ui.locator('#login [name=password]')
    assert.ok(await input.evaluate((el, expected) => location.origin === expected, origin))
    await ui.locator('[name=username]').fill(user)
    const value = typeof password === 'string' ? password : password[user]
    assert.ok(value)
    await input.fill(value).catch(() => { throw Error('Synthetic login input failed') })
    await click(ui, '登录')
    await idle(ui)
    assert.equal(await ui.locator('#project').inputValue(), 'lab')
    assert.ok((await ui.locator('.identity').innerText()).includes(user))
  }
  async function ordinary(user) {
    const ctx = await browser.newContext({ locale: 'zh-CN', serviceWorkers: 'block' })
    contexts.push(ctx)
    await ctx.route('**/*', route =>
      new URL(route.request().url()).origin === origin ? route.continue() : route.abort())
    const tab = await ctx.newPage()
    await tab.goto(origin)
    await login(user, tab)
    return tab
  }
  const writes = []
  function observe(req) {
    if (!req.url().startsWith(api + '/') || req.method() === 'GET') return
    const route = req.url().slice(api.length)
    if (route === '/snapshots' || route.startsWith('/uploads/')) {
      writes.push(req.method() + ' ' + route.replace(/\/[0-9a-f]{32}/, '/id'))
    }
  }
  let grantedBy
  page.on('request', observe)
  try {
    await login('alice')
    const bob = await ordinary('bob')
    await visible(bob, '暂无可读取的数据')
    const mentor = await ordinary('mentor')
    await click(lab, '成果快照')
    await visible(lab, '还没有快照')
    await click(lab, '数据目录')
    await click(lab, '开始新实验')
    await connect(lab, 1)
    const result = await calculate(page, lab, workspace)
    await preview(lab, result)
    await click(dialog(lab), '取消')
    assert.deepEqual(writes, [])
    console.log('PASS personal DSH MCP, local station results, source prefill and cancel without upload')

    await click(lab, '分享成果')
    await preview(lab, result)
    await Promise.all([
      page.waitForResponse(r => r.url() === api + '/snapshots' && r.status() === 403),
      click(dialog(lab), '确认并上传'),
    ])
    await idle(lab)
    assert.deepEqual(writes, ['POST /snapshots'])
    await grant(mentor, true)
    grantedBy = mentor
    await click(lab, '分享成果')
    await preview(lab, result)
    let published = false
    await page.route(api + '/uploads/*/publish', async route => {
      published = (await route.fetch({ maxRedirects: 0 })).ok()
      await route.abort()
    }, { times: 1 })
    await click(dialog(lab), '确认并上传')
    await visible(lab, '重新验证')
    assert.ok(published)
    await click(lab, '重新验证')
    await visible(lab, '已核实，快照已发布。')
    await idle(lab)
    assert.equal(await lab.locator('article').count(), 1)
    assert.deepEqual(writes, ['POST /snapshots', 'POST /snapshots', 'PUT /uploads/id/0', 'PUT /uploads/id/1', 'POST /uploads/id/publish'])
    await checkCopy(bob, mentor, result, api)
    grantedBy = null
    console.log('PASS denied recipient, grant, lost receipt, one immutable snapshot, stale download denied')

    await click(lab, '数据目录')
    await connect(lab, 1)
    await click(lab, '预览')
    await lab.locator('dialog pre').waitFor()
    await page.route(api + '/files/*', route => route.fulfill({ status: 502 }), { times: 1 })
    await click(dialog(lab), '下载文件')
    await visible(lab, '重新验证')
    assert.equal(await lab.locator('dialog > *, article, [data-action=run]').count(), 0)
    await click(lab, '重新验证')
    await visible(lab, 'rain.csv')
    assert.equal(await lab.locator('[data-action=run]').count(), 0)
    await connect(lab, 1)
    // Browser offline blocks even the local host's attempt to unregister the tool.
    await page.context().setOffline(true)
    await visible(lab, '重新验证')
    await page.context().setOffline(false)
    await click(lab, '重新验证')
    await connect(lab, 1)
    const project = lab.locator('#project')
    if (await project.locator('[value=second]').count()) {
      await project.selectOption('second')
      await visible(lab, '暂无可读取的数据')
      assert.equal(await lab.locator('#assistant-status, [data-action=run]').count(), 0)
      await connect(lab, 0)
      await project.selectOption('lab')
      await visible(lab, 'rain.csv')
      assert.equal(await lab.locator('#assistant-status, [data-action=run]').count(), 0)
      await connect(lab, 1)
      console.log('PASS DSH project switch, explicit reauthorization for each scope')
    }
    await click(lab, '退出登录')
    await login('bob')
    await visible(lab, '暂无可读取的数据')
    await connect(lab, 0)
    assert.equal(await lab.locator('[data-action=run]').count(), 0)
    await click(lab, '断开并吊销')
    await visible(lab, '连接助手')
    await grant(mentor, true)
    grantedBy = mentor
    await click(lab, '刷新')
    await connect(lab, 1)
    await grant(mentor, false)
    grantedBy = null
    // The stale button is still visible. Native MCP must recheck the catalog
    // and reject before creating a local copy for the second account.
    const before = readdirSync(workspace)
    await click(lab, '在本机复算')
    await idle(lab)
    await visible(lab, '暂无可读取的数据')
    assert.deepEqual(readdirSync(workspace), before)
    assert.equal(await lab.locator('#assistant-status, [data-action=run]').count(), 0)
    for (const ui of [lab, bob, mentor]) {
      await click(ui, '退出登录')
      await ui.locator('#login').waitFor()
    }
    console.log('PASS 502, browser offline, reconnect, DSH identity switch, stale MCP denial and logout')
  } finally {
    page.off('request', observe)
    try {
      if (grantedBy && await grantedBy.locator('.grant').filter({ hasText: 'bob' }).getByText('撤销授权').isVisible()) {
        await grant(grantedBy, false)
      }
    } finally {
      await Promise.all(contexts.map(ctx => ctx.close()))
    }
  }
}
